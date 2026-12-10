"""Explicit local OpenAI credential storage outside the project.

Call load_credentials only at application startup or explicit local setup.
Environment variables take precedence. Public results never contain the key.
"""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

MAX_BYTES = 16384


def credential_path(path=None):
    return Path(path) if path is not None else Path.home() / 'Library' / 'Application Support' / 'AtlasIQ' / 'ai.json'


def _validate(key, model):
    if not isinstance(key, str) or not re.fullmatch(r'sk-[A-Za-z0-9_-]{12,508}', key):
        raise ValueError('Invalid OpenAI API key format.')
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}', model):
        raise ValueError('Invalid OpenAI model name.')


def public_status():
    model = os.environ.get('OPENAI_MODEL', '').strip()
    return {'configured': bool(model and os.environ.get('OPENAI_API_KEY', '').strip()), 'model': model or None}


def save_credentials(key, model, path=None):
    """Atomically persist validated credentials; never return or log a key."""
    _validate(key, model)
    target = credential_path(path)
    temporary = None
    try:
        parent = target.parent
        if parent.is_symlink() or target.is_symlink():
            raise OSError('Unsafe credential path')
        parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if parent.stat().st_uid != os.getuid():
            raise OSError('Credential folder has a different owner')
        os.chmod(parent, 0o700)
        fd, temporary = tempfile.mkstemp(prefix='.ai-', suffix='.tmp', dir=parent)
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump({'api_key': key, 'model': model}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        temporary = None
    except (OSError, ValueError, TypeError):
        raise ValueError('Local AI credentials could not be saved securely.') from None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return {'configured': True, 'model': model}


def load_credentials(path=None):
    """Fill missing environment values, preserving supplied environment credentials.

    Invalid/insecure saved state leaves the environment untouched and returns a
    sanitized diagnostic. A fully configured environment needs no file access.
    """
    if public_status()['configured']:
        return public_status()
    target = credential_path(path)
    try:
        if target.parent.is_symlink():
            raise ValueError('Unsafe parent')
        parent = target.parent.stat()
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
            raise ValueError('Unsafe parent permissions')
        fd = os.open(target, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > MAX_BYTES:
                raise ValueError('Unsafe credential file')
            raw = source.read(MAX_BYTES + 1)
        if len(raw.encode('utf-8')) > MAX_BYTES:
            raise ValueError('Oversize credential file')
        saved = json.loads(raw)
        key, model = saved['api_key'], saved['model']
        _validate(key, model)
    except FileNotFoundError:
        return public_status()
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return {**public_status(), 'error': 'Saved AI credentials unavailable or not secured. Configure the connection again locally.'}
    if not os.environ.get('OPENAI_API_KEY', '').strip():
        os.environ['OPENAI_API_KEY'] = key
    if not os.environ.get('OPENAI_MODEL', '').strip():
        os.environ['OPENAI_MODEL'] = model
    return public_status()
