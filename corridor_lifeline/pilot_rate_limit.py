"""Pilot API rate limiting: per-tenant and per-route token/sliding windows (A305).

Pure stdlib backend utility. Existing ``mining_server.MiningService.limited``
is a shared fixed 60-second count window keyed by raw tuples and does not emit
Retry-After. This module provides a standalone, deterministic-clock limiter
that a future coordinated wiring lane can use without changing that server
method in this lane.

Features:
  * Token-bucket and sliding-window policies, selectable independently for the
    per-tenant bucket and each per-route bucket.
  * Deterministic clock injection via ``clock`` and optional explicit ``now``
    values; no wall-clock sleeps or background threads.
  * Integer ``retry_after_seconds`` (ceil seconds, minimum 1) on every denied
    decision and ``Retry-After`` only on denied outcomes via ``headers()``.
  * Tenant isolation: buckets include a SHA-256 digest of the tenant identity
    and route scope, never the raw tenant id, email, cookie or token; no
    logging is performed in this module.
  * A denied route/tenant check does not consume tokens from the other bucket.

Callers must supply trusted, non-empty tenant ids. This module is rate-limit
enforcement support, not authentication or tenant authorization.
"""
from collections import deque
from dataclasses import dataclass
import hashlib
import json
import math
import re
import threading
import time
from typing import Optional

_MAX_TENANT_ID_LENGTH = 256
_SAFE_ROUTE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:{} /-]{0,127}$')
_EPSILON = 1e-12


def _finite_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{label} must be a finite number')
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f'{label} must be a finite number')
    return number


@dataclass(frozen=True)
class TokenBucketPolicy:
    """Burst capacity tokens refilled continuously at ``refill_per_second``."""
    capacity: int
    refill_per_second: float

    def __post_init__(self):
        if type(self.capacity) is not int or self.capacity < 1:
            raise ValueError('capacity must be a positive integer')
        object.__setattr__(
            self, 'refill_per_second',
            _finite_number(self.refill_per_second, 'refill_per_second'))
        if self.refill_per_second <= 0:
            raise ValueError('refill_per_second must be positive')


@dataclass(frozen=True)
class SlidingWindowPolicy:
    """At most ``limit`` weighted requests in any rolling ``window_seconds``."""
    limit: int
    window_seconds: float

    def __post_init__(self):
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError('limit must be a positive integer')
        object.__setattr__(
            self, 'window_seconds',
            _finite_number(self.window_seconds, 'window_seconds'))
        if self.window_seconds <= 0:
            raise ValueError('window_seconds must be positive')


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    algorithm: str

    def headers(self):
        result = {
            'X-RateLimit-Limit': str(self.limit),
            'X-RateLimit-Remaining': str(max(0, self.remaining)),
        }
        if not self.allowed and self.retry_after_seconds > 0:
            result['Retry-After'] = str(self.retry_after_seconds)
        return result


@dataclass(frozen=True)
class RateLimitOutcome:
    allowed: bool
    limiting_scope: Optional[str]
    limit: int
    remaining: int
    retry_after_seconds: int
    algorithm: str
    tenant: RateLimitDecision
    route: Optional[RateLimitDecision] = None

    def headers(self):
        result = {
            'X-RateLimit-Limit': str(self.limit),
            'X-RateLimit-Remaining': str(max(0, self.remaining)),
        }
        if not self.allowed and self.retry_after_seconds > 0:
            result['Retry-After'] = str(self.retry_after_seconds)
        return result


def _validate_cost(cost, maximum):
    if type(cost) is not int or cost < 1:
        raise ValueError('cost must be a positive integer')
    if cost > maximum:
        raise ValueError('cost must not exceed the configured limit')
    return cost


def _validate_now(now):
    return _finite_number(now, 'clock value')


def _digest_key(parts):
    """Hash arbitrary key material so raw tenant/secret values never become keys."""
    payload = json.dumps(list(parts), ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), default=str).encode(
                             'utf-8', 'backslashreplace')
    return hashlib.sha256(b'atlasiq-pilot-rate-limit-v1\0' + payload).hexdigest()


def _validate_route_name(route):
    if not isinstance(route, str) or not _SAFE_ROUTE_RE.fullmatch(route):
        raise ValueError('route must be a safe route name of at most 128 characters')
    return route


def _validate_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > _MAX_TENANT_ID_LENGTH):
        raise ValueError('tenant_id must be a non-empty string of at most 256 characters')
    try:
        tenant_id.encode('utf-8')
    except UnicodeError:
        raise ValueError('tenant_id must be valid text') from None
    return tenant_id


def _policy_for_limiter(policy):
    if isinstance(policy, TokenBucketPolicy):
        return 'token_bucket'
    if isinstance(policy, SlidingWindowPolicy):
        return 'sliding_window'
    raise ValueError('policy must be TokenBucketPolicy or SlidingWindowPolicy')


class TokenBucketLimiter:
    """Thread-safe token bucket with an injectable deterministic clock."""
    algorithm = 'token_bucket'

    def __init__(self, policy, *, clock=None):
        _policy_for_limiter(policy)
        if not isinstance(policy, TokenBucketPolicy):
            raise ValueError('TokenBucketLimiter requires TokenBucketPolicy')
        self.policy = policy
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.RLock()
        self._buckets = {}

    def _time(self, now):
        return _validate_now(self._clock() if now is None else now)

    def _evaluate(self, key, cost, now, consume):
        cost = _validate_cost(cost, self.policy.capacity)
        moment = self._time(now)
        digest = _digest_key(('bucket', key))
        with self._lock:
            state = self._buckets.get(digest)
            if state is None:
                tokens = float(self.policy.capacity)
                last = moment
            else:
                tokens, last = state
                elapsed = max(0.0, moment - last)
                tokens = min(float(self.policy.capacity),
                             tokens + elapsed * self.policy.refill_per_second)
                if moment > last:
                    last = moment
            if tokens + _EPSILON >= cost:
                tokens_after = max(0.0, tokens - cost)
                if consume:
                    self._buckets[digest] = (tokens_after, last)
                remaining = int(math.floor(tokens_after + 1e-9))
                return RateLimitDecision(
                    True, self.policy.capacity, max(0, remaining), 0,
                    self.algorithm)
            deficit = cost - tokens
            wait = deficit / self.policy.refill_per_second
            retry_after = max(1, int(math.ceil(wait - _EPSILON)))
            remaining = int(math.floor(tokens + 1e-9))
            return RateLimitDecision(
                False, self.policy.capacity, max(0, remaining), retry_after,
                self.algorithm)

    def peek(self, key, *, cost=1, now=None):
        return self._evaluate(key, cost, now, consume=False)

    def check(self, key, *, cost=1, now=None):
        return self._evaluate(key, cost, now, consume=True)

    def clear(self):
        with self._lock:
            self._buckets.clear()

    @property
    def bucket_count(self):
        with self._lock:
            return len(self._buckets)


class SlidingWindowLimiter:
    """Thread-safe weighted sliding-window limiter with injectable clock."""
    algorithm = 'sliding_window'

    def __init__(self, policy, *, clock=None):
        _policy_for_limiter(policy)
        if not isinstance(policy, SlidingWindowPolicy):
            raise ValueError('SlidingWindowLimiter requires SlidingWindowPolicy')
        self.policy = policy
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.RLock()
        self._events = {}

    def _time(self, now):
        return _validate_now(self._clock() if now is None else now)

    def _evaluate(self, key, cost, now, consume):
        cost = _validate_cost(cost, self.policy.limit)
        moment = self._time(now)
        digest = _digest_key(('bucket', key))
        window = self.policy.window_seconds
        with self._lock:
            events = list(self._events.get(digest, ()))
            events = [item for item in events if moment - item[0] < window]
            events.sort(key=lambda item: item[0])
            total = sum(item[1] for item in events)
            if total + cost <= self.policy.limit:
                remaining = self.policy.limit - (total + cost)
                if consume:
                    events.append((moment, cost))
                    self._events[digest] = deque(events)
                return RateLimitDecision(
                    True, self.policy.limit, remaining, 0, self.algorithm)
            need = total + cost - self.policy.limit
            freed = 0
            expire_at = moment
            for timestamp, weight in events:
                freed += weight
                if freed >= need:
                    expire_at = timestamp + window
                    break
            wait = max(0.0, expire_at - moment)
            retry_after = max(1, int(math.ceil(wait - _EPSILON)))
            if consume:
                self._events[digest] = deque(events)
            return RateLimitDecision(
                False, self.policy.limit, max(0, self.policy.limit - total),
                retry_after, self.algorithm)

    def peek(self, key, *, cost=1, now=None):
        return self._evaluate(key, cost, now, consume=False)

    def check(self, key, *, cost=1, now=None):
        return self._evaluate(key, cost, now, consume=True)

    def clear(self):
        with self._lock:
            self._events.clear()

    @property
    def bucket_count(self):
        with self._lock:
            return len(self._events)


def _build_limiter(policy, clock):
    kind = _policy_for_limiter(policy)
    if kind == 'token_bucket':
        return TokenBucketLimiter(policy, clock=clock)
    return SlidingWindowLimiter(policy, clock=clock)


def _safe_digest(scope, tenant_bytes, route=None):
    payload = json.dumps([scope, tenant_bytes.hex(), route], separators=(',', ':'),
                         ensure_ascii=True).encode('ascii')
    return hashlib.sha256(b'atlasiq-pilot-rate-limit-v1\0' + payload).hexdigest()


class PilotRateLimiter:
    """Combined per-tenant and per-route limiter.

    ``tenant_policy`` applies across all routes for each tenant. Each entry in
    ``route_policies`` applies per tenant for that configured route only.
    Unconfigured routes receive tenant-level limiting only; the caller-supplied
    route string is never stored in a bucket key. Bucket keys store only
    SHA-256 digests, so raw tenant ids and accidental secret values are not
    retained in keys or represented in outcome/repr data.
    """

    def __init__(self, *, tenant_policy, route_policies=None, clock=None):
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.RLock()
        _policy_for_limiter(tenant_policy)
        self._tenant_limiter = _build_limiter(tenant_policy, self._clock)
        self._route_limiters = {}
        if route_policies is not None:
            if not isinstance(route_policies, dict):
                raise ValueError('route_policies must be a mapping')
            for route, policy in route_policies.items():
                self.register_route(route, policy)

    def register_route(self, route, policy):
        route = _validate_route_name(route)
        _policy_for_limiter(policy)
        with self._lock:
            self._route_limiters[route] = _build_limiter(policy, self._clock)

    def check(self, tenant_id, route, *, cost=1, now=None):
        tenant_id = _validate_tenant_id(tenant_id)
        moment = _validate_now(self._clock() if now is None else now)
        tenant_key = _safe_digest('tenant', tenant_id.encode('utf-8'))
        route_limiter = None
        route_key = None
        if isinstance(route, str):
            route_limiter = self._route_limiters.get(route)
            if route_limiter is not None:
                route_key = _safe_digest('route', tenant_id.encode('utf-8'), route)
        with self._lock:
            tenant_peek = self._tenant_limiter.peek(
                tenant_key, cost=cost, now=moment)
            if not tenant_peek.allowed:
                return RateLimitOutcome(
                    False, 'tenant', tenant_peek.limit, tenant_peek.remaining,
                    tenant_peek.retry_after_seconds, tenant_peek.algorithm,
                    tenant_peek, None)
            route_peek = None
            if route_limiter is not None:
                route_peek = route_limiter.peek(route_key, cost=cost, now=moment)
                if not route_peek.allowed:
                    return RateLimitOutcome(
                        False, 'route', route_peek.limit, route_peek.remaining,
                        route_peek.retry_after_seconds, route_peek.algorithm,
                        tenant_peek, route_peek)
            tenant_decision = self._tenant_limiter.check(
                tenant_key, cost=cost, now=moment)
            route_decision = None
            if route_limiter is not None:
                route_decision = route_limiter.check(
                    route_key, cost=cost, now=moment)
            primary = route_decision if route_decision is not None else tenant_decision
            return RateLimitOutcome(
                True, None, primary.limit, primary.remaining, 0, primary.algorithm,
                tenant_decision, route_decision)

    def clear(self):
        with self._lock:
            self._tenant_limiter.clear()
            for limiter in self._route_limiters.values():
                limiter.clear()
