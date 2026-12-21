"""A305 deterministic tests for pilot per-tenant/per-route rate limiting.

Pure synthetic fixtures only: explicit fake clocks / explicit ``now`` values,
no HTTP server, temp database, sleeps, wall-clock timing, providers or secrets.
"""
import json
import math
import re
import unittest

from corridor_lifeline import pilot_rate_limit as rate_limit


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TokenBucketTests(unittest.TestCase):
    def test_burst_refill_boundaries_retry_after_and_cost(self):
        clock = FakeClock(100.0)
        limiter = rate_limit.TokenBucketLimiter(
            rate_limit.TokenBucketPolicy(capacity=3, refill_per_second=1.0),
            clock=clock)
        decisions = [limiter.check('tenant-a') for _ in range(3)]
        self.assertEqual([item.allowed for item in decisions], [True, True, True])
        self.assertEqual([item.remaining for item in decisions], [2, 1, 0])
        self.assertEqual({item.retry_after_seconds for item in decisions}, {0})
        # Burst exhausted at t=100: retry_after is 1s (ceil of 1/1).
        denied = limiter.check('tenant-a')
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.remaining, 0)
        self.assertEqual(denied.retry_after_seconds, 1)
        self.assertEqual(denied.headers().get('Retry-After'), '1')
        # Still inside the same second: ceil(0.001) -> 1.
        denied_inside = limiter.check('tenant-a', now=100.999)
        self.assertFalse(denied_inside.allowed)
        self.assertEqual(denied_inside.retry_after_seconds, 1)
        # At exact +1.0s one token is available and consumed.
        allowed = limiter.check('tenant-a', now=101.0)
        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.remaining, 0)
        self.assertEqual(allowed.retry_after_seconds, 0)
        # Weighted burst cost=2 requires two refilled tokens.
        denied_cost = limiter.check('tenant-a', cost=2, now=102.0)
        self.assertFalse(denied_cost.allowed)
        self.assertEqual(denied_cost.retry_after_seconds, 1)
        cost_ok = limiter.check('tenant-a', cost=2, now=103.0)
        self.assertTrue(cost_ok.allowed)
        self.assertEqual(cost_ok.remaining, 0)
        self.assertEqual(limiter.bucket_count, 1)
        limiter.clear()
        self.assertEqual(limiter.bucket_count, 0)

    def test_fractional_refill_ceils_retry_after_deterministically(self):
        limiter = rate_limit.TokenBucketLimiter(
            rate_limit.TokenBucketPolicy(capacity=2, refill_per_second=0.5),
            clock=lambda: 0.0)
        self.assertTrue(limiter.check('k').allowed)
        self.assertTrue(limiter.check('k').allowed)
        denied = limiter.check('k')
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.retry_after_seconds, 2)
        # 0.5 tokens at t=1: still denied, wait 0.5s -> ceil 1.
        self.assertFalse(limiter.check('k', now=1.0).allowed)
        self.assertEqual(limiter.check('k', now=1.0).retry_after_seconds, 1)
        # Exact t=2.0: one token refilled, allowed.
        self.assertTrue(limiter.check('k', now=2.0).allowed)
        self.assertEqual(limiter.check('k', now=2.0).remaining, 0)


class SlidingWindowTests(unittest.TestCase):
    def test_sliding_window_burst_boundary_and_sliding_expiry(self):
        clock = FakeClock(1000.0)
        limiter = rate_limit.SlidingWindowLimiter(
            rate_limit.SlidingWindowPolicy(limit=3, window_seconds=60.0),
            clock=clock)
        self.assertEqual(
            [limiter.check('tenant-a').allowed for _ in range(3)],
            [True, True, True])
        denied = limiter.check('tenant-a')
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.remaining, 0)
        self.assertEqual(denied.retry_after_seconds, 60)
        self.assertEqual(denied.headers().get('Retry-After'), '60')
        # 0.001s before expiry: one second (ceil) remains.
        nearly = limiter.check('tenant-a', now=1059.999)
        self.assertFalse(nearly.allowed)
        self.assertEqual(nearly.retry_after_seconds, 1)
        # Exact 60s boundary: old events expire; a new burst of 3 starts here.
        boundary = [limiter.check('tenant-a', now=1060.0) for _ in range(3)]
        self.assertEqual([item.allowed for item in boundary], [True, True, True])
        self.assertEqual([item.remaining for item in boundary], [2, 1, 0])
        self.assertEqual(limiter.check('tenant-a', now=1060.0).retry_after_seconds,
                         60)

        # Sliding (not fixed-window): events at 0 and 30; at t=60 only the
        # oldest (t=0) expires, and at t=65 recovery waits for t=30 -> t=90.
        sliding = rate_limit.SlidingWindowLimiter(
            rate_limit.SlidingWindowPolicy(limit=2, window_seconds=60.0),
            clock=lambda: 0.0)
        self.assertTrue(sliding.check('k', now=0.0).allowed)
        self.assertTrue(sliding.check('k', now=30.0).allowed)
        self.assertTrue(sliding.check('k', now=60.0).allowed)
        partial = sliding.check('k', now=65.0)
        self.assertFalse(partial.allowed)
        self.assertEqual(partial.retry_after_seconds, 25)
        self.assertTrue(sliding.check('k', now=90.0).allowed)

    def test_weighted_cost_and_cost_bounds(self):
        limiter = rate_limit.SlidingWindowLimiter(
            rate_limit.SlidingWindowPolicy(limit=5, window_seconds=10.0),
            clock=lambda: 0.0)
        first = limiter.check('k', cost=2)
        self.assertTrue(first.allowed)
        self.assertEqual(first.remaining, 3)
        second = limiter.check('k', cost=3, now=1.0)
        self.assertTrue(second.allowed)
        self.assertEqual(second.remaining, 0)
        denied = limiter.check('k', cost=1, now=1.5)
        self.assertFalse(denied.allowed)
        # t=0 weight 2 expires at 10; t=1 weight3 expires at 11.
        self.assertEqual(denied.retry_after_seconds, 9)
        self.assertTrue(limiter.check('k', cost=1, now=10.0).allowed)
        with self.assertRaises(ValueError):
            limiter.check('k', cost=6)
        with self.assertRaises(ValueError):
            limiter.check('k', cost=0)
        with self.assertRaises(ValueError):
            limiter.check('k', cost=True)


class CombinedTenantRouteTests(unittest.TestCase):
    def make_limiter(self, clock):
        return rate_limit.PilotRateLimiter(
            tenant_policy=rate_limit.TokenBucketPolicy(
                capacity=3, refill_per_second=1.0),
            route_policies={
                'runway': rate_limit.SlidingWindowPolicy(
                    limit=2, window_seconds=10.0),
                'readings': rate_limit.TokenBucketPolicy(
                    capacity=5, refill_per_second=2.0),
                'GET /api/pilot/sites/{site_id}/runway':
                    rate_limit.SlidingWindowPolicy(limit=4, window_seconds=20.0),
            },
            clock=clock)

    def test_tenant_route_boundaries_isolation_and_retry_headers(self):
        clock = FakeClock(100.0)
        limiter = self.make_limiter(clock)
        first = limiter.check('tenant-a', 'runway')
        second = limiter.check('tenant-a', 'runway')
        self.assertTrue(first.allowed and second.allowed)
        self.assertIsNone(first.limiting_scope)
        self.assertEqual((first.limit, first.remaining), (2, 1))
        self.assertEqual((first.tenant.remaining, first.route.remaining), (2, 1))
        self.assertEqual((second.limit, second.remaining), (2, 0))
        self.assertEqual((second.tenant.remaining, second.route.remaining), (1, 0))
        self.assertNotIn('Retry-After', second.headers())
        self.assertEqual(second.headers()['X-RateLimit-Limit'], '2')
        self.assertEqual(second.headers()['X-RateLimit-Remaining'], '0')

        # Route bucket denies third runway call; tenant token is NOT consumed.
        denied_route = limiter.check('tenant-a', 'runway')
        self.assertFalse(denied_route.allowed)
        self.assertEqual(denied_route.limiting_scope, 'route')
        self.assertEqual(denied_route.retry_after_seconds, 10)
        self.assertEqual(denied_route.headers()['Retry-After'], '10')
        self.assertTrue(denied_route.tenant.allowed)
        # Peeked tenant decision is hypothetical post-cost remaining (0); the
        # actual token is proved unconsumed by the next route call succeeding.
        self.assertEqual(denied_route.tenant.remaining, 0)

        # Another route for tenant A still works and consumes the last tenant
        # token; its own route bucket is independent from 'runway'.
        other_route = limiter.check('tenant-a', 'readings')
        self.assertTrue(other_route.allowed)
        self.assertEqual(other_route.tenant.remaining, 0)
        self.assertEqual(other_route.route.remaining, 4)

        # Tenant-level limit now denies even though route 'readings' has room.
        denied_tenant = limiter.check('tenant-a', 'readings')
        self.assertFalse(denied_tenant.allowed)
        self.assertEqual(denied_tenant.limiting_scope, 'tenant')
        self.assertEqual(denied_tenant.retry_after_seconds, 1)
        self.assertEqual(denied_tenant.headers()['Retry-After'], '1')
        self.assertEqual(denied_tenant.tenant.remaining, 0)
        self.assertIsNone(denied_tenant.route)

        # Tenant B is fully isolated: A's exhausted tenant token bucket and
        # A's exhausted route events do not reduce B's capacity.
        b_first = limiter.check('tenant-b', 'runway')
        b_second = limiter.check('tenant-b', 'runway')
        self.assertTrue(b_first.allowed and b_second.allowed)
        self.assertEqual((b_first.tenant.remaining, b_first.route.remaining), (2, 1))
        self.assertEqual((b_second.tenant.remaining, b_second.route.remaining), (1, 0))
        self.assertFalse(limiter.check('tenant-b', 'runway').allowed)

        # Advance deterministic clock by 1s: A's tenant token refills, but its
        # 'runway' sliding window still denies without consuming that token.
        clock.advance(1.0)
        a_runway_still = limiter.check('tenant-a', 'runway')
        self.assertFalse(a_runway_still.allowed)
        self.assertEqual(a_runway_still.limiting_scope, 'route')
        self.assertEqual(a_runway_still.retry_after_seconds, 9)
        self.assertTrue(a_runway_still.tenant.allowed)
        self.assertEqual(a_runway_still.tenant.remaining, 0)
        # Now the still-available tenant token is spent on a different route;
        # tenant-level denial follows without touching route buckets.
        self.assertTrue(limiter.check('tenant-a', 'readings').allowed)
        self.assertEqual(limiter.check('tenant-a', 'readings').limiting_scope, 'tenant')
        # At exact +10s from t=100 (t=110) runway events expire and A can call.
        clock.advance(9.0)
        self.assertTrue(limiter.check('tenant-a', 'runway').allowed)
        # Route name containing safe path template works as a separate bucket.
        path_route = limiter.check('tenant-a', 'GET /api/pilot/sites/{site_id}/runway')
        self.assertTrue(path_route.allowed)
        self.assertEqual(path_route.route.limit, 4)
        self.assertEqual(path_route.route.remaining, 3)
        self.assertGreater(clock.calls, 0)

    def test_swapped_algorithms_and_unconfigured_route_have_safe_behavior(self):
        clock = FakeClock(500.0)
        limiter = rate_limit.PilotRateLimiter(
            tenant_policy=rate_limit.SlidingWindowPolicy(
                limit=2, window_seconds=5.0),
            route_policies={
                'runway': rate_limit.TokenBucketPolicy(
                    capacity=1, refill_per_second=0.5),
            },
            clock=clock)
        self.assertTrue(limiter.check('tenant-a', 'runway').allowed)
        # Route token bucket burst 1 denies with 2s retry, not consuming
        # tenant sliding event.
        denied = limiter.check('tenant-a', 'runway')
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.limiting_scope, 'route')
        self.assertEqual(denied.retry_after_seconds, 2)
        # Unconfigured route only applies the tenant sliding-window limit.
        self.assertTrue(limiter.check('tenant-a', 'unknown-route').allowed)
        self.assertFalse(limiter.check('tenant-a', 'another-route').allowed)
        self.assertEqual(limiter.check('tenant-a', 'another-route').limiting_scope,
                         'tenant')
        # Explicit now overrides the injected clock deterministically: at
        # now=505 the tenant events (t=500) expired and route token refilled;
        # the immediate repeat consumes it and is route-denied.
        first_override = limiter.check('tenant-a', 'runway', now=505.0)
        self.assertTrue(first_override.allowed)
        second_override = limiter.check('tenant-a', 'runway', now=505.0)
        self.assertFalse(second_override.allowed)
        self.assertEqual(second_override.limiting_scope, 'route')
        self.assertEqual(second_override.retry_after_seconds, 2)


class DeterminismSafetyAndValidationTests(unittest.TestCase):
    def test_clock_injection_repeatable_and_clear(self):
        def run(clock):
            limiter = rate_limit.PilotRateLimiter(
                tenant_policy=rate_limit.TokenBucketPolicy(2, 1.0),
                route_policies={
                    'runway': rate_limit.SlidingWindowPolicy(1, 10.0)},
                clock=clock)
            return [
                limiter.check('tenant-a', 'runway').__dict__,
                limiter.check('tenant-a', 'runway').__dict__,
                limiter.check('tenant-a', 'runway', now=clock.now + 10.0).__dict__,
            ]

        clock_a = FakeClock(1.0)
        clock_b = FakeClock(1.0)
        result_a = run(clock_a)
        result_b = run(clock_b)
        self.assertEqual(result_a, result_b)
        self.assertEqual([item['allowed'] for item in result_a],
                         [True, False, True])
        self.assertEqual(result_a[1]['limiting_scope'], 'route')
        self.assertEqual(result_a[1]['retry_after_seconds'], 10)

        limiter = rate_limit.PilotRateLimiter(
            tenant_policy=rate_limit.TokenBucketPolicy(1, 1.0), clock=lambda: 0.0)
        limiter.check('tenant-a', 'runway')
        self.assertEqual(limiter._tenant_limiter.bucket_count, 1)
        limiter.clear()
        self.assertEqual(limiter._tenant_limiter.bucket_count, 0)

    def test_no_secret_values_in_keys_repr_headers_or_outcomes(self):
        secret_tenant = 'customer.private@example.com'
        secret_token = 'secret-bearer-token-456'
        secret_cookie = 'super-secret-cookie-value'
        secret_route = '/api/pilot/runway?token=' + secret_token
        rendered_outputs = []

        limiter = rate_limit.PilotRateLimiter(
            tenant_policy=rate_limit.TokenBucketPolicy(2, 1.0),
            route_policies={
                'runway': rate_limit.SlidingWindowPolicy(1, 10.0)},
            clock=FakeClock(10.0))
        for _ in range(3):
            outcome = limiter.check(secret_tenant, 'runway')
            rendered_outputs.append(repr(outcome))
            rendered_outputs.append(json.dumps(outcome.headers(), sort_keys=True))
        # Unconfigured route with secret-looking query/token is not stored.
        limiter.check(secret_tenant, secret_route)
        rendered_outputs.append(repr(limiter))
        self.assertNotIn(secret_tenant, repr(limiter))
        self.assertNotIn(secret_token, repr(limiter))
        self.assertNotIn(secret_route, repr(limiter))
        tenant_keys = tuple(limiter._tenant_limiter._buckets)
        route_keys = tuple(
            key for child in limiter._route_limiters.values()
            for key in list(getattr(child, '_buckets', {}))
            + list(getattr(child, '_events', {})))
        self.assertTrue(tenant_keys and route_keys)
        for key in tenant_keys + route_keys:
            self.assertRegex(key, r'^[0-9a-f]{64}$')
        combined = '\n'.join(rendered_outputs) + '\n' + repr(tenant_keys) + repr(route_keys)
        for secret in (secret_tenant, secret_token, secret_cookie, secret_route):
            self.assertNotIn(secret, combined)
        self.assertNotIn('key', rendered_outputs[0].lower())
        self.assertNotIn('secret', combined)

        # Low-level limiter also hashes raw keys and leaves no raw key in state.
        low = rate_limit.TokenBucketLimiter(
            rate_limit.TokenBucketPolicy(1, 1.0), clock=lambda: 0.0)
        self.assertTrue(low.check(secret_cookie).allowed)
        keys = tuple(low._buckets)
        self.assertEqual(len(keys), 1)
        self.assertRegex(keys[0], r'^[0-9a-f]{64}$')
        self.assertNotIn(secret_cookie, repr(keys))
        self.assertNotIn(secret_cookie, repr(low._buckets))

    def test_policy_cost_clock_and_identifier_validation(self):
        for kwargs in (
                {'capacity': 0, 'refill_per_second': 1.0},
                {'capacity': True, 'refill_per_second': 1.0},
                {'capacity': 1, 'refill_per_second': 0.0},
                {'capacity': 1, 'refill_per_second': math.nan},
                {'capacity': 1, 'refill_per_second': math.inf}):
            with self.assertRaises(ValueError):
                rate_limit.TokenBucketPolicy(**kwargs)
        for kwargs in (
                {'limit': 0, 'window_seconds': 1.0},
                {'limit': False, 'window_seconds': 1.0},
                {'limit': 1, 'window_seconds': 0.0},
                {'limit': 1, 'window_seconds': math.nan}):
            with self.assertRaises(ValueError):
                rate_limit.SlidingWindowPolicy(**kwargs)

        limiter = rate_limit.PilotRateLimiter(
            tenant_policy=rate_limit.TokenBucketPolicy(2, 1.0),
            route_policies={
                'runway': rate_limit.SlidingWindowPolicy(2, 10.0)},
            clock=lambda: 0.0)
        with self.assertRaisesRegex(ValueError, 'tenant_id'):
            limiter.check('', 'runway')
        with self.assertRaisesRegex(ValueError, 'tenant_id'):
            limiter.check('x' * 257, 'runway')
        with self.assertRaisesRegex(ValueError, 'clock'):
            limiter.check('tenant-a', 'runway', now=math.nan)
        with self.assertRaisesRegex(ValueError, 'cost'):
            limiter.check('tenant-a', 'runway', cost=0)
        with self.assertRaisesRegex(ValueError, 'cost'):
            limiter.check('tenant-a', 'runway', cost=3)
        secret_route = 'bad?token=secret-bearer-token-456'
        with self.assertRaisesRegex(ValueError, '^route must be a safe') as caught:
            rate_limit.PilotRateLimiter(
                tenant_policy=rate_limit.TokenBucketPolicy(1, 1.0),
                route_policies={secret_route: rate_limit.SlidingWindowPolicy(1, 1.0)})
        self.assertNotIn(secret_route, str(caught.exception))
        with self.assertRaises(ValueError):
            limiter.register_route('other?bad', rate_limit.SlidingWindowPolicy(1, 1.0))
        with self.assertRaises(ValueError):
            rate_limit.PilotRateLimiter(
                tenant_policy={'capacity': 1}, clock=lambda: 0.0)


if __name__ == '__main__':
    unittest.main()
