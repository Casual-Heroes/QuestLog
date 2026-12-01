# QuestLog Web - authentication & OAuth views

import re
import time
import json
import hmac
import hashlib
import logging
import secrets
import urllib.parse
import requests as _requests

from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages, auth
from django_ratelimit.decorators import ratelimit
from django.contrib.auth import authenticate, login as django_login, logout as django_logout
from django.contrib.auth.models import User as DjangoUser
from django.contrib.sessions.models import Session
from django.utils import timezone
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.core import signing
from django.core.mail import EmailMultiAlternatives, send_mail
from django.utils.html import escape
from django.conf import settings as django_settings
from django.middleware.csrf import get_token

from sqlalchemy import or_, text as sa_text
from .models import WebUser, WebCreatorProfile, WebReferral, WebSiteConfig, WebFlair, WebUserFlair, WebEarlyAccessCode, WebXpEvent, WebHeroPointEvent, WebCommunityMember, WebUserTOTP, WebUserGame
from app.db import get_db_session
from app.trusted_client_ip import trusted_client_ip
from app.utils.secure_http import require_secure_transport
from .fluxer_webhooks import notify_member_signup_log as _log_new_member
from .member_welcome import ensure_member_joined_post
from .discord_protection import (
    BLOCKED_STATUSES,
    REASON_MESSAGES,
    STATUS_APPEAL_PENDING,
    apply_discord_assessment,
    assess_discord_identity,
    grandfather_discord_user,
    is_discord_restricted,
    moderation_reasons_for,
    protection_reason_codes,
    protection_reason_messages,
)
from .helpers import (
    get_web_user, web_login_required, STEAM_API_KEY, safe_redirect_url,
    award_hero_points, award_legacy, XP_TO_HP_THRESHOLD, HP_PER_THRESHOLD, HP_PER_LEVEL, _get_level_for_xp,
)
from .steam_auth import (
    get_steam_login_url,
    verify_steam_login,
    get_steam_user_profile,
)

logger = logging.getLogger(__name__)

_DISCORD_DASHBOARD_SESSION_KEYS = (
    'discord_user',
    'discord_admin_guilds',
    'discord_all_guilds',
    'discord_session_id',
    'discord_session_username',
    'discord_session_ts',
)


def _capture_discord_dashboard_session(request):
    """Copy established Discord identity across Django auth rotation."""
    return {
        key: request.session[key]
        for key in _DISCORD_DASHBOARD_SESSION_KEYS
        if key in request.session
    }


def _restore_discord_dashboard_session(request, values):
    for key, value in values.items():
        request.session[key] = value
    if values:
        request.session.modified = True

# Discord OAuth constants for the QuestLog account-linking flow.
# Uses a dedicated redirect URI separate from the bot-dashboard OAuth flow.
_DISCORD_CLIENT_ID     = django_settings.DISCORD_CLIENT_ID
_DISCORD_CLIENT_SECRET = django_settings.DISCORD_CLIENT_SECRET
_DISCORD_REDIRECT_URI_QL  = django_settings.DISCORD_REDIRECT_URI_QL
_DISCORD_REDIRECT_URI_SSO = getattr(django_settings, 'DISCORD_REDIRECT_URI_SSO',
    'https://questlog.casual-heroes.com/auth/discord/sso/callback/')
_DISCORD_AUTH_URL  = 'https://discord.com/api/oauth2/authorize'
_DISCORD_TOKEN_URL = 'https://discord.com/api/oauth2/token'
_DISCORD_API       = 'https://discord.com/api/v10'


def _store_discord_oauth_tokens(user, token_data):
    """Keep refreshable Discord credentials encrypted for recurring audits."""
    from app.utils.encryption import encrypt_token

    access_token = token_data.get('access_token')
    refresh_token = token_data.get('refresh_token')
    expires_in = int(token_data.get('expires_in') or 0)
    if access_token:
        user.discord_access_token_enc = encrypt_token(access_token)
    if refresh_token:
        user.discord_refresh_token_enc = encrypt_token(refresh_token)
    user.discord_token_expires_at = (
        int(time.time()) + expires_in if expires_in else None
    )

# Fluxer OAuth constants for QuestLog account linking.
_FLUXER_CLIENT_ID       = django_settings.FLUXER_CLIENT_ID
_FLUXER_CLIENT_SECRET   = django_settings.FLUXER_CLIENT_SECRET
_FLUXER_REDIRECT_URI_QL  = django_settings.FLUXER_REDIRECT_URI_QL
_FLUXER_REDIRECT_URI_SSO = getattr(django_settings, 'FLUXER_REDIRECT_URI_SSO',
    'https://questlog.casual-heroes.com/auth/fluxer/sso/callback/')
_FLUXER_AUTH_URL        = 'https://web.fluxer.app/oauth2/authorize'
_FLUXER_TOKEN_URL       = 'https://api.fluxer.app/v1/oauth2/token'
_FLUXER_USERINFO_URL    = 'https://api.fluxer.app/v1/oauth2/userinfo'


def csrf_failure(request, reason=''):
    """Render a CSP-compatible recovery page for expired or mismatched forms."""
    logger.warning(
        "CSRF validation failed for %s: %s",
        request.path,
        reason or 'unspecified reason',
    )
    journey_form = (request.method == 'POST' and request.path.startswith('/ffxiv/tools/journeys/')
                    and request.POST.get('action') in ('set_automatic_collections', 'set_collection_ai'))
    if journey_form:
        from django.urls import Resolver404, resolve
        from questlog_ffxiv_journeys.workspace import get_db_session, owned, private
        try:
            match = resolve(request.path)
        except Resolver404:
            match = None
        viewer = get_web_user(request) if match and match.url_name == 'ffxiv_journey' else None
        if viewer is not None:
            from sqlalchemy.exc import SQLAlchemyError
            from django.http import Http404
            try:
                with get_db_session() as db:
                    owned(db, viewer.id, match.kwargs['token'])
            except (Http404, SQLAlchemyError):
                pass
            else:
                return private(render(request, 'questlog_web/partials/ffxiv_journey_stale_form.html',
                                      {'journey_url':request.path+'?tab=settings','web_user':viewer}, status=403))
    if request.path.startswith('/api/'):
        response = JsonResponse({
            'error': 'Your secure form token expired. Please try again.',
            'code': 'csrf_failed',
        }, status=403)
        response['X-QuestLog-CSRF-Failed'] = '1'
    else:
        response = render(
            request,
            'questlog_web/csrf_failure.html',
            {'desktop_authorize_post': request.method == 'POST' and request.path in (
                '/alfador-ai/authorize/', '/alfador-tracker/authorize/',
            )},
            status=403,
        )
    response['Cache-Control'] = 'no-store'
    return response


@require_http_methods(['GET'])
def csrf_token_refresh(request):
    """Issue a fresh masked token for one same-origin mutation retry."""
    response = JsonResponse({'csrf_token': get_token(request)})
    response['Cache-Control'] = 'no-store'
    return response


def _get_remote_ip(request):
    """Return the client IP already validated and rewritten by nginx."""
    return trusted_client_ip(request)


def _verify_turnstile(token: str, remote_ip: str) -> bool:
    """Server-side verify a Cloudflare Turnstile token. Returns True if valid."""
    secret = django_settings.TURNSTILE_SECRET_KEY
    if not secret:
        return True  # Not configured (dev/test) - don't block
    if not token:
        return False
    try:
        resp = _requests.post(
            'https://challenges.cloudflare.com/turnstile/v0/siteverify',
            data={'secret': secret, 'response': token, 'remoteip': remote_ip},
            timeout=5,
        )
        return bool(resp.json().get('success'))
    except Exception:
        logger.warning("Turnstile verification request failed")
        return False  # Fail closed


# --- Email verification helpers ---

VERIFY_SALT = 'email-verify'
VERIFY_MAX_AGE = 60 * 60 * 24 * 3  # 3 days

RESET_SALT = 'password-reset'
RESET_MAX_AGE = 60 * 60  # 1 hour


def _make_verify_token(user_id):
    """Create a signed, time-limited verification token."""
    return signing.dumps({'uid': user_id}, salt=VERIFY_SALT)


def _send_verification_email(request, django_user):
    """Send account verification email."""
    token = _make_verify_token(django_user.pk)
    verify_url = request.build_absolute_uri(f'/verify-email/{token}/')
    safe_username = escape(django_user.username)
    safe_verify_url = escape(verify_url)
    try:
        message = EmailMultiAlternatives(
            subject='Verify your QuestLog email',
            body=(
                f"Hi {django_user.username},\n\n"
                f"Confirm this email address for your QuestLog account:\n\n"
                f"{verify_url}\n\n"
                f"This link expires in 3 days.\n\n"
                f"If you did not create a QuestLog account, you can ignore this email.\n\n"
                f"QuestLog\n"
                f"https://questlog.casual-heroes.com/"
            ),
            from_email=django_settings.DEFAULT_FROM_EMAIL,
            to=[django_user.email],
        )
        message.attach_alternative(
            (
                '<!doctype html><html><body style="margin:0;background:#0a0a0a;'
                'font-family:Arial,sans-serif;color:#e5e7eb">'
                '<div style="max-width:560px;margin:0 auto;padding:40px 24px">'
                '<p style="margin:0 0 12px;color:#818cf8;font-size:12px;'
                'font-weight:700;letter-spacing:.12em;text-transform:uppercase">QuestLog</p>'
                '<h1 style="margin:0 0 16px;color:#fff;font-size:28px">Verify your email</h1>'
                f'<p style="line-height:1.6">Hi {safe_username},</p>'
                '<p style="line-height:1.6">Confirm this email address for your QuestLog account.</p>'
                f'<p style="margin:28px 0"><a href="{safe_verify_url}" style="display:inline-block;'
                'padding:13px 20px;border-radius:10px;background:#4f46e5;color:#fff;'
                'font-weight:700;text-decoration:none">Verify my email</a></p>'
                '<p style="color:#9ca3af;font-size:13px;line-height:1.6">This link expires in 3 days. '
                'If you did not create a QuestLog account, you can ignore this email.</p>'
                '<p style="margin-top:28px;color:#6b7280;font-size:12px">'
                'questlog.casual-heroes.com</p></div></body></html>'
            ),
            'text/html',
        )
        message.send(fail_silently=False)
        logger.info(f"Verification email sent to {django_user.username}")
        return True
    except Exception as e:
        logger.error(f"Failed to send verification email to {django_user.username}: {e}")
        return False


FOUNDING_FLAIR_NAME = 'Founding Member'
FOUNDING_FLAIR_LIMIT = 999999  # No hard cap - time-gated instead (available_until on the flair row)


def _maybe_award_founding_flair(user, db):
    """
    Award the Founding Member flair on first login during the eligibility window.

    Early Access (now - June 3):  flair.available_from not yet reached, but early
    access users get it immediately regardless (they earned it).

    Open Beta (June 6 - July 6):  flair.available_from <= now <= flair.available_until
    - any new registration qualifies.

    Outside the window: skip silently.
    """
    import time as _time
    try:
        flair = db.query(WebFlair).filter_by(name=FOUNDING_FLAIR_NAME, enabled=True).first()
        if not flair:
            return
        already_has = db.query(WebUserFlair).filter_by(user_id=user.id, flair_id=flair.id).first()
        if already_has:
            return

        now_ts = int(_time.time())
        # During early access: award regardless of available_from (early access users earn it)
        # During open beta window: award if within available_from / available_until
        # After window closes: don't award
        if flair.available_until and now_ts > flair.available_until:
            return  # Window closed
        # If available_from is set and we're before it, only award if user has an early access code
        if flair.available_from and now_ts < flair.available_from:
            # Check if this user registered with an early-access invite code
            has_early_access = db.execute(
                sa_text("SELECT 1 FROM web_early_access_codes WHERE used_by_user_id=:uid LIMIT 1"),
                {'uid': user.id}
            ).fetchone()
            if not has_early_access:
                return  # Not in early access, and open beta hasn't started yet

        db.add(WebUserFlair(user_id=user.id, flair_id=flair.id))
        if not user.active_flair_id:
            user.active_flair_id = flair.id
        db.commit()
        owner_count = db.query(WebUserFlair).filter_by(flair_id=flair.id).count()
        logger.info('Founding Member flair awarded to user %s (total owners: %d)', user.username, owner_count)
    except Exception as e:
        logger.error('_maybe_award_founding_flair failed for user %s: %s', user.username, e)


@ratelimit(key='ip', rate='20/m', block=True)
def ql_login(request, early_access_bypass=False):
    """Site login - username + password via Django auth."""
    if request.session.get('web_user_id'):
        web_user = getattr(request, 'web_user', None) or get_web_user(request)
        if web_user:
            request.web_user = web_user
            return redirect(safe_redirect_url(request.GET.get('next', '/discover/')))

    if not early_access_bypass:
        with get_db_session() as db:
            cfg = db.query(WebSiteConfig).filter_by(key='logins_disabled').first()
            if cfg and cfg.value == '1':
                return render(request, 'questlog_web/login.html', {'logins_disabled': True})

    turnstile_site_key = getattr(django_settings, 'TURNSTILE_SITE_KEY', '')

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        next_url = safe_redirect_url(request.POST.get('next', ''))

        # Turnstile check on early access login
        if early_access_bypass and turnstile_site_key:
            if not _verify_turnstile(request.POST.get('cf-turnstile-response', ''), _get_remote_ip(request)):
                logger.warning("Turnstile failed on early access login from %s", _get_remote_ip(request))
                messages.error(request, "Security check failed. Please try again.")
                return render(request, 'questlog_web/login.html', {
                    'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                    'next': next_url,
                    'early_access_bypass': True,
                    'turnstile_site_key': turnstile_site_key,
                })

        # Turnstile check on early access login
        if early_access_bypass and turnstile_site_key:
            if not _verify_turnstile(request.POST.get('cf-turnstile-response', ''), _get_remote_ip(request)):
                logger.warning("Turnstile failed on early access login from %s", _get_remote_ip(request))
                messages.error(request, "Security check failed. Please try again.")
                return render(request, 'questlog_web/login.html', {
                    'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                    'next': next_url,
                    'early_access_bypass': True,
                    'turnstile_site_key': turnstile_site_key,
                })

        django_user = authenticate(request, username=username, password=password)
        if django_user is None:
            from .observability import capture_request_event
            capture_request_event(
                request,
                event_type="identity.authentication.failed",
                outcome="failure",
                subject_type="account",
                subject_id=username or "unknown",
                reason_code="authentication-rejected",
                attributes={
                    "method": "password",
                    "failure_reason": "authentication-rejected",
                },
            )
            logger.warning("Failed login attempt from %s", _get_remote_ip(request))
            # Check if this is an unverified account (inactive but correct password)
            try:
                pending = DjangoUser.objects.get(username__iexact=username)
                if not pending.is_active and pending.check_password(password):
                    messages.warning(request, 'Your email is not yet verified. Check your inbox or use the resend link below.')
                    return render(request, 'questlog_web/login.html', {
                        'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                        'next': next_url,
                        'pending_verification': pending.email,
                        'early_access_bypass': early_access_bypass,
                        'turnstile_site_key': turnstile_site_key,
                    })
            except DjangoUser.DoesNotExist:
                pass
            messages.error(request, "Invalid username or password.")
            return render(request, 'questlog_web/login.html', {
                'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                'next': next_url,
                'early_access_bypass': early_access_bypass,
                'turnstile_site_key': turnstile_site_key,
            })

        discord_dashboard_session = _capture_discord_dashboard_session(request)
        django_login(request, django_user)
        request.session.cycle_key()
        _restore_discord_dashboard_session(request, discord_dashboard_session)
        from .observability import capture_request_event
        capture_request_event(
            request,
            event_type="identity.authentication.succeeded",
            outcome="success",
            subject_type="account",
            subject_id=username,
            reason_code="credentials-accepted",
            attributes={"method": "password"},
        )

        with get_db_session() as db:
            user = db.query(WebUser).filter_by(username=django_user.username).first()
            if not user:
                now  = int(time.time())
                user = WebUser(
                    username     = django_user.username,
                    display_name = django_user.get_full_name() or django_user.username,
                    created_at   = now,
                    updated_at   = now,
                    last_login_at= now,
                )
                db.add(user)
                db.commit()
                db.refresh(user)
            else:
                user.last_login_at = int(time.time())
                user.updated_at    = int(time.time())
                db.commit()
                db.refresh(user)

            if user.is_disabled:
                django_logout(request)
                messages.error(request, "This account has been disabled. Contact support if you believe this is an error.")
                return render(request, 'questlog_web/login.html', {
                    'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                    'next': next_url,
                    'early_access_bypass': early_access_bypass,
                    'turnstile_site_key': turnstile_site_key,
                })

            if user.is_banned:
                django_logout(request)
                reason = f": {user.ban_reason}" if user.ban_reason else ""
                messages.error(request, f"This account has been banned{reason}.")
                return render(request, 'questlog_web/login.html', {
                    'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                    'next': next_url,
                    'early_access_bypass': early_access_bypass,
                    'turnstile_site_key': turnstile_site_key,
                })

            if not user.email_verified:
                django_logout(request)
                request.session['pending_verification_uid'] = django_user.pk
                request.session['pending_verification_email'] = django_user.email
                messages.warning(request, "Please verify your email before logging in. Check your inbox or request a new link below.")
                return render(request, 'questlog_web/login.html', {
                    'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
                    'next': next_url,
                    'pending_verification': django_user.email,
                    'early_access_bypass': early_access_bypass,
                    'turnstile_site_key': turnstile_site_key,
                })

            _maybe_award_founding_flair(user, db)

            totp = db.query(WebUserTOTP).filter_by(user_id=user.id, is_enabled=True).first()
            if totp:
                # Don't write web_user_id yet - hold the login pending until
                # totp_verify confirms the second factor, or the password alone
                # would be sufficient to reach a full session.
                django_logout(request)
                request.session['web_2fa_pending_user_id'] = user.id
                request.session['web_2fa_pending_is_admin'] = bool(user.is_admin)
                request.session['web_2fa_pending_next'] = safe_redirect_url(next_url)
                request.session.modified = True
                return redirect('2fa/verify/')

            request.session['web_user_id']       = user.id
            request.session['web_user_name']     = user.username
            request.session['web_user_avatar']   = user.avatar_url or ''
            request.session['web_user_is_admin'] = bool(user.is_admin)
            request.session.modified = True

        messages.success(request, f"Welcome back, {user.display_name or user.username}!")
        return redirect(safe_redirect_url(next_url))

    next_url = safe_redirect_url(request.GET.get('next', ''))
    pending_email = request.session.get('pending_verification_email', '')
    return render(request, 'questlog_web/login.html', {
        'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
        'next': next_url,
        'pending_verification': pending_email,
        'early_access_bypass': early_access_bypass,
        'turnstile_site_key': turnstile_site_key,
    })


# Usernames that could impersonate staff or cause confusion
_RESERVED_USERNAMES = frozenset({
    'admin', 'administrator', 'root', 'superuser', 'moderator', 'mod',
    'staff', 'support', 'help', 'info', 'contact', 'system', 'service',
    'questlog', 'questlogbot', 'casualheroes', 'casual_heroes',
    'bot', 'api', 'null', 'undefined', 'anonymous', 'guest', 'official',
})

# Known disposable email domains - block spam/throwaway registrations
_DISPOSABLE_EMAIL_DOMAINS = frozenset({
    'mailinator.com', 'guerrillamail.com', 'tempmail.com', 'throwaway.email',
    'sharklasers.com', 'guerrillamailblock.com', 'grr.la', 'guerrillamail.info',
    'spam4.me', 'trashmail.com', 'trashmail.me', 'dispostable.com',
    'yopmail.com', 'maildrop.cc', 'discard.email', 'fakeinbox.com',
    'mailnull.com', 'spamgourmet.com', 'spamgourmet.net', 'spamgourmet.org',
    'checkyourform.xyz', 'tempr.email', 'getnada.com', 'mailnesia.com',
    'mailnull.com', 'spamfree24.org', 'mohmal.com', 'temp-mail.org',
    'tempinbox.com', 'spamevader.com', 'shieldemail.com',
})


@ratelimit(key='ip', rate='10/h', block=True)
def ql_admin_login(request):
    """
    Admin-only login gate - hardened with Turnstile, honeypot, and timing check.
    Only accounts with is_admin=True in WebUser can ever authenticate here.
    No hints are given if a non-admin account attempts access.
    """
    if request.session.get('web_user_id') and request.session.get('web_user_is_admin'):
        return redirect('admin/')

    ctx = {'turnstile_site_key': django_settings.TURNSTILE_SITE_KEY}

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        # 1. Honeypot
        if request.POST.get('website', ''):
            logger.warning(f"Admin login honeypot triggered from {_get_remote_ip(request)}")
            messages.error(request, "Invalid credentials.")
            return render(request, 'questlog_web/admin_login.html', ctx)

        # 2. Timing - missing or malformed _ts is rejected (fail closed, not silently skipped)
        _ts_raw = request.POST.get('_ts', '').strip()
        if not _ts_raw:
            logger.warning(f"Admin login missing _ts from {_get_remote_ip(request)}")
            messages.error(request, "Invalid credentials.")
            return render(request, 'questlog_web/admin_login.html', ctx)
        try:
            elapsed = int(time.time()) - int(_ts_raw)
            if elapsed < 3 or elapsed > 3600:
                logger.warning(f"Admin login timing check failed ({elapsed}s) from {_get_remote_ip(request)}")
                messages.error(request, "Invalid credentials.")
                return render(request, 'questlog_web/admin_login.html', ctx)
        except (ValueError, TypeError):
            logger.warning(f"Admin login malformed _ts '{_ts_raw}' from {_get_remote_ip(request)}")
            messages.error(request, "Invalid credentials.")
            return render(request, 'questlog_web/admin_login.html', ctx)

        # 3. Turnstile
        if not _verify_turnstile(request.POST.get('cf-turnstile-response', ''), _get_remote_ip(request)):
            logger.warning(f"Admin login Turnstile failed from {_get_remote_ip(request)}")
            messages.error(request, "Security check failed. Please try again.")
            return render(request, 'questlog_web/admin_login.html', ctx)

        # Authenticate
        django_user = authenticate(request, username=username, password=password)
        if django_user is None:
            logger.warning(f"Admin login auth failed from {_get_remote_ip(request)}")
            messages.error(request, "Invalid credentials.")
            return render(request, 'questlog_web/admin_login.html', ctx)

        # Admin check - always return same error to avoid oracle
        with get_db_session() as db:
            user = db.query(WebUser).filter_by(username=django_user.username).first()
            if not user or not user.is_admin or user.is_banned or user.is_disabled:
                logger.warning(f"Non-admin/banned account blocked at admin login from {_get_remote_ip(request)}")
                messages.error(request, "Invalid credentials.")
                return render(request, 'questlog_web/admin_login.html', ctx)

            discord_dashboard_session = _capture_discord_dashboard_session(request)
            django_login(request, django_user)
            request.session.cycle_key()
            _restore_discord_dashboard_session(request, discord_dashboard_session)
            user.last_login_at = int(time.time())
            user.updated_at    = int(time.time())
            db.commit()
            db.refresh(user)

            totp = db.query(WebUserTOTP).filter_by(user_id=user.id, is_enabled=True).first()
            if totp:
                django_logout(request)
                request.session['web_2fa_pending_user_id'] = user.id
                request.session['web_2fa_pending_is_admin'] = True
                request.session['web_2fa_pending_next'] = 'admin/'
                request.session.modified = True
                return redirect('2fa/verify/')

            request.session['web_user_id']       = user.id
            request.session['web_user_name']     = user.username
            request.session['web_user_avatar']   = user.avatar_url or ''
            request.session['web_user_is_admin'] = True
            request.session.modified = True

        logger.info(f"Admin login successful: '{username}' from {_get_remote_ip(request)}")
        return redirect('admin/')

    return render(request, 'questlog_web/admin_login.html', ctx)


@require_http_methods(['POST'])
@ratelimit(key='ip', rate='15/m', block=True)
def api_check_invite(request):
    """
    POST api/register/check-invite/
    Validates an invite code without marking it used.
    Returns {valid: true, redirect: 'register/?invite=CODE'} or {valid: false, error: '...'}.
    Used by the early access gate on the registration page.
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'valid': False, 'error': 'Invalid request.'}, status=400)

    code = str(data.get('code', '')).strip().upper()
    if not code:
        return JsonResponse({'valid': False, 'error': 'Enter an invite code.'})

    with get_db_session() as db:
        obj = db.query(WebEarlyAccessCode).filter_by(
            code=code, is_revoked=False
        ).filter(WebEarlyAccessCode.used_by_user_id == None).first()
        if not obj:
            return JsonResponse({'valid': False, 'error': 'That code is invalid or has already been used.'})

    params = {'invite': code}
    next_url = safe_redirect_url(data.get('next', ''), default='')
    if next_url:
        params['next'] = next_url

    return JsonResponse({
        'valid': True,
        'redirect': f"register/?{urllib.parse.urlencode(params)}",
    })


_ONBOARDING_INTENTS = {'build', 'tracker', 'players', 'community'}
_ONBOARDING_DESTINATIONS = {'soulslike', 'ffxiv', 'survival', 'generic'}
_ONBOARDING_EVENTS = {
    'onboarding_viewed',
    'onboarding_game_selected',
    'onboarding_intent_selected',
    'onboarding_action_started',
}
_ONBOARDING_MAX_AGE = 7 * 24 * 60 * 60


def _clean_onboarding_game(value):
    """Keep a short display-safe game label in the visitor's session only."""
    value = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(value or ''))
    return re.sub(r'\s+', ' ', value).strip()[:120]


def _clean_onboarding_id(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _capture_onboarding_query(request):
    """Persist explicit landing-page context before registration navigation."""
    if request.method != 'GET':
        return
    game = _clean_onboarding_game(request.GET.get('game'))
    if not game:
        return
    intent = str(request.GET.get('intent') or 'tracker').strip().lower()
    destination = str(request.GET.get('destination') or 'generic').strip().lower()
    request.session['questlog_onboarding'] = {
        'game': game,
        'intent': intent if intent in _ONBOARDING_INTENTS else 'tracker',
        'destination': (
            destination if destination in _ONBOARDING_DESTINATIONS else 'generic'
        ),
        'next': safe_redirect_url(
            request.GET.get('next') or '/my-questlog/',
            default='/my-questlog/',
        ),
        'igdb_id': _clean_onboarding_id(request.GET.get('igdb_id')),
        'steam_app_id': _clean_onboarding_id(request.GET.get('steam_app_id')),
        'selected_at': int(time.time()),
    }
    request.session.modified = True


def _save_onboarding_game(user_id, state):
    """Create or enrich the selected library game after account creation."""
    game_name = _clean_onboarding_game((state or {}).get('game'))
    if not user_id or not game_name:
        return False
    igdb_id = _clean_onboarding_id(state.get('igdb_id'))
    steam_app_id = _clean_onboarding_id(state.get('steam_app_id'))
    now = int(time.time())
    try:
        with get_db_session() as db:
            query = db.query(WebUserGame).filter(WebUserGame.web_user_id == user_id)
            if steam_app_id:
                existing = query.filter(WebUserGame.steam_app_id == steam_app_id).first()
            elif igdb_id:
                existing = query.filter(WebUserGame.igdb_id == igdb_id).first()
            else:
                existing = query.filter(WebUserGame.name == game_name).first()
            if not existing:
                existing = query.filter(
                    WebUserGame.name == game_name,
                    WebUserGame.steam_app_id.is_(None),
                ).first()
            if existing:
                existing.status = 'playing'
                existing.updated_at = now
                if igdb_id and existing.igdb_id is None:
                    existing.igdb_id = igdb_id
                if steam_app_id and existing.steam_app_id is None:
                    existing.steam_app_id = steam_app_id
                db.commit()
                return False
            db.add(WebUserGame(
                web_user_id=user_id,
                igdb_id=igdb_id,
                steam_app_id=steam_app_id,
                name=game_name,
                cover_url=(
                    f'https://shared.steamstatic.com/store_item_assets/steam/apps/'
                    f'{steam_app_id}/library_600x900.jpg'
                    if steam_app_id else None
                ),
                status='playing',
                platform='PC' if steam_app_id else None,
                added_at=now,
                updated_at=now,
            ))
            db.commit()
        return True
    except Exception as exc:
        logger.warning(
            'Could not save onboarding game %r for user %s: %s',
            game_name,
            user_id,
            exc,
        )
        return False


def _active_onboarding_state(request):
    """Return a recent, valid onboarding choice without trusting client fields."""
    state = request.session.get('questlog_onboarding')
    if not isinstance(state, dict):
        return {}
    try:
        selected_at = int(state.get('selected_at') or 0)
    except (TypeError, ValueError):
        selected_at = 0
    if not selected_at or int(time.time()) - selected_at > _ONBOARDING_MAX_AGE:
        request.session.pop('questlog_onboarding', None)
        return {}

    intent = str(state.get('intent') or '').lower()
    destination = str(state.get('destination') or '').lower()
    next_url = safe_redirect_url(state.get('next') or '', default='')
    return {
        'game': _clean_onboarding_game(state.get('game')),
        'intent': intent if intent in _ONBOARDING_INTENTS else '',
        'destination': (
            destination if destination in _ONBOARDING_DESTINATIONS else 'generic'
        ),
        'next': next_url,
        'igdb_id': _clean_onboarding_id(state.get('igdb_id')),
        'steam_app_id': _clean_onboarding_id(state.get('steam_app_id')),
        'selected_at': selected_at,
    }


def _onboarding_return_message(state):
    game = state.get('game') if state else ''
    intent = state.get('intent') if state else ''
    if not game:
        return "Your QuestLog is ready. Let's get you back to what you were doing."
    labels = {
        'build': 'your build',
        'tracker': 'your progress',
        'players': 'the players and groups you were looking at',
        'community': 'the communities you were looking at',
    }
    subject = labels.get(intent)
    if subject:
        return f"Your QuestLog is ready. Let's get back to {subject} for {game}."
    return f"Your QuestLog is ready. Let's get back to {game}."


def _registration_intent(next_url, onboarding=None):
    """Describe the account benefit that matches the visitor's destination."""
    onboarding = onboarding or {}
    selected_intent = onboarding.get('intent') or ''
    selected_game = onboarding.get('game') or ''
    selected_destination = onboarding.get('destination') or ''
    destination = str(next_url or '').lower()
    if selected_intent == 'build' or '/soulslike/builder' in destination or '/soulslike/builds' in destination:
        return {
            'key': 'build',
            'eyebrow': 'Your build, your way',
            'headline': 'Keep building from where you left off.',
            'lead': 'Save this build, follow every version, and return whenever you are ready to try the next idea.',
            'card_title': 'Save this build to your QuestLog',
            'card_subtitle': 'Keep the build and its history connected to you.',
            'discord_cta': 'Save This Build with Discord',
            'email_cta': 'Create My QuestLog',
            'return_note': "We'll bring you back to this build after you join.",
            'preview_title': 'Your build, saved and connected',
            'preview_label': 'Continue where you left off',
            'preview_item': selected_game or 'Your saved build',
            'benefits': (
                ('fa-history', 'amber', 'Keep the history', 'See earlier versions and how the build evolved.'),
                ('fa-pen', 'indigo', 'Make it yours', 'Edit, organize, and refine it whenever you return.'),
                ('fa-route', 'emerald', 'Take it into a run', 'Connect the build to a tracked gaming journey.'),
            ),
        }
    if selected_intent == 'tracker' and selected_destination != 'soulslike':
        return {
            'key': 'tracker',
            'eyebrow': 'Keep your game connected',
            'headline': 'Come back to the game, not a blank page.',
            'lead': 'Keep the tools, progress, and people around this game connected to your QuestLog so the next visit starts in the right place.',
            'card_title': 'Keep this with your QuestLog',
            'card_subtitle': 'Make your QuestLog, then we will bring you right back.',
            'discord_cta': 'Continue with Discord',
            'email_cta': 'Create My QuestLog',
            'return_note': "We'll bring you back after you join.",
            'preview_title': 'Your game and everything around it',
            'preview_label': 'You were looking at',
            'preview_item': selected_game or 'Your game',
            'benefits': (
                ('fa-bookmark', 'amber', 'Keep your place', 'Return to the game and tools you were already using.'),
                ('fa-toolbox', 'indigo', 'Find the useful parts', 'See the tools QuestLog has for this game.'),
                ('fa-user-group', 'emerald', 'See who is playing', 'Find players and groups without starting over.'),
            ),
        }
    if selected_intent == 'tracker' or '/soulslike/tracker' in destination or '/soulslike/runs' in destination:
        return {
            'key': 'tracker',
            'eyebrow': 'Your run, your progress',
            'headline': 'Keep every part of the journey together.',
            'lead': 'Your bosses, deaths, build, and breakthroughs stay connected - even when real life pauses the run.',
            'card_title': 'Keep your run connected',
            'card_subtitle': 'Create your free QuestLog and keep your run connected.',
            'discord_cta': 'Continue My Run with Discord',
            'email_cta': 'Create My QuestLog',
            'return_note': "We'll bring you back to your run after you join.",
            'preview_title': 'Your progress, live and saved',
            'preview_label': 'Pick up next session',
            'preview_item': selected_game or 'Your tracked journey',
            'benefits': (
                ('fa-desktop', 'indigo', 'Sync EldenTracker', 'Connect the desktop app to your QuestLog.'),
                ('fa-skull', 'amber', 'Track deaths and bosses', 'Keep accurate progress throughout the run.'),
                ('fa-trophy', 'emerald', 'Claim your live rank', 'See where your completed run stands.'),
            ),
        }
    if selected_intent == 'players':
        return {
            'key': 'players',
            'eyebrow': 'Find people who play what you play',
            'headline': 'You already picked the game. Let\'s find the people.',
            'lead': 'See who is playing, what they are planning, and whether the group fits before you commit your time.',
            'card_title': 'Join the players on QuestLog',
            'card_subtitle': 'Make your QuestLog, then keep looking from where you left off.',
            'discord_cta': 'Continue with Discord',
            'email_cta': 'Create My QuestLog',
            'return_note': "We'll bring you right back after you join.",
            'preview_title': 'Your games and the people playing them',
            'preview_label': 'You were looking for players in',
            'preview_item': selected_game or 'Your game',
            'benefits': (
                ('fa-user-group', 'emerald', 'See who is playing', 'Start with the game instead of a blank people search.'),
                ('fa-calendar-days', 'indigo', 'Find the right time', 'Compare upcoming groups and planned sessions.'),
                ('fa-shield-alt', 'violet', 'Know where they play', 'Find the communities connected to the game.'),
            ),
        }
    if selected_intent == 'community' or any(path in destination for path in ('/communities', '/lfg', '/groups', '/calendar')):
        return {
            'key': 'community',
            'eyebrow': 'Find your people',
            'headline': 'Find people who fit the way you play.',
            'lead': 'Meet players who share your games, pace, and schedule - without pressure to be online every night.',
            'card_title': 'Find your people on QuestLog',
            'card_subtitle': 'Create your free QuestLog and find the right crew for your next session.',
            'discord_cta': 'Find My People with Discord',
            'email_cta': 'Create My QuestLog',
            'return_note': "We'll bring you back to the community after you join.",
            'preview_title': 'Your games, people, and communities',
            'preview_label': 'Built around your games',
            'preview_item': selected_game or 'Players who fit your pace',
            'benefits': (
                ('fa-users', 'emerald', 'Find co-op partners', 'Connect by game, schedule, platform, and playstyle.'),
                ('fa-shield-alt', 'violet', 'Join communities', 'Find a group that feels like home.'),
                ('fa-calendar-days', 'indigo', 'Plan game nights', 'Create or join sessions that fit real life.'),
            ),
        }
    return {
        'key': 'general',
        'eyebrow': 'Your games. One QuestLog.',
        'headline': 'Keep the good runs, builds, and people with you.',
        'lead': 'Tell QuestLog what you play. We will help you keep your progress, find the right tools, and meet people playing the same games.',
        'card_title': 'Create your QuestLog',
        'card_subtitle': 'Start with your games and we will show you where to go.',
        'discord_cta': 'Create My QuestLog with Discord',
        'email_cta': 'Create My QuestLog',
        'return_note': '',
        'preview_title': 'Your games, progress, and people',
        'preview_label': 'Start with what you play',
        'preview_item': selected_game or 'Choose a game',
        'benefits': (
            ('fa-skull', 'amber', 'Track every journey', 'Runs, deaths, bosses, builds, and collections.'),
            ('fa-shield-alt', 'indigo', 'Share what you create', 'Publish builds and progress for the community.'),
            ('fa-users', 'emerald', 'Find your people', 'LFG, communities, game nights, and hosted servers.'),
        ),
    }


_REGISTRATION_FUNNEL_EVENTS = {
    'registration_viewed',
    'registration_method_selected',
    'email_form_started',
    'registration_submit_attempted',
    'registration_native_validation_failed',
    'registration_submitted',
    'registration_validation_failed',
    'registration_succeeded',
}
_REGISTRATION_FUNNEL_INTENTS = {'general', 'build', 'tracker', 'players', 'community'}
_REGISTRATION_FUNNEL_METHODS = {'none', 'email', 'discord', 'fluxer'}
_REGISTRATION_FUNNEL_DETAILS = {
    'none', 'security', 'invite', 'username', 'email', 'password',
    'turnstile', 'submitted_too_quickly', 'password_mismatch',
    'password_strength', 'duplicate', 'server', 'success',
}


def _registration_device(request):
    """Return a broad device class without storing the user agent."""
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    if any(marker in user_agent for marker in ('ipad', 'tablet', 'kindle')):
        return 'tablet'
    if any(marker in user_agent for marker in ('mobile', 'android', 'iphone')):
        return 'mobile'
    return 'desktop'


def _registration_funnel_identity(request):
    """Return a one-way session identifier used only for funnel deduplication."""
    token = request.session.get('registration_funnel_id')
    if not token:
        token = secrets.token_urlsafe(24)
        request.session['registration_funnel_id'] = token
        request.session.modified = True
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _registration_funnel_source(request):
    """Keep a coarse acquisition source and campaign in session across OAuth."""
    has_campaign_params = bool(request.GET.get('utm_source') or request.GET.get('utm_campaign'))
    if request.method == 'GET' and (
        'registration_funnel_source' not in request.session or has_campaign_params
    ):
        source = request.GET.get('utm_source', '').strip().lower()
        campaign = request.GET.get('utm_campaign', '').strip().lower()
        if not source:
            referrer = request.META.get('HTTP_REFERER', '').lower()
            if 'discord.' in referrer or 'discord.com' in referrer:
                source = 'discord'
            elif 'fluxer.' in referrer:
                source = 'fluxer'
            elif 'google.' in referrer:
                source = 'google'
            elif 'questlog.casual-heroes.com' in referrer or 'casual-heroes.com' in referrer:
                source = 'internal'
            else:
                source = 'referral' if referrer else 'direct'
        clean_source = re.sub(r'[^a-z0-9_.-]', '', source)[:10] or 'direct'
        clean_campaign = re.sub(r'[^a-z0-9_.-]', '', campaign)[:10] or 'none'
        request.session['registration_funnel_source'] = clean_source
        request.session['registration_funnel_campaign'] = clean_campaign
    return (
        request.session.get('registration_funnel_source', 'direct'),
        request.session.get('registration_funnel_campaign', 'none'),
    )


def _record_registration_event(request, event, intent='general', method='none',
                               detail='none', user_id=None):
    """Record only allowlisted registration metadata, never submitted values."""
    if event not in _REGISTRATION_FUNNEL_EVENTS:
        return False
    intent = intent if intent in _REGISTRATION_FUNNEL_INTENTS else 'general'
    method = method if method in _REGISTRATION_FUNNEL_METHODS else 'none'
    detail = detail if detail in _REGISTRATION_FUNNEL_DETAILS else 'none'
    source, campaign = _registration_funnel_source(request)
    context = '|'.join((
        f'intent={intent}',
        f'method={method}',
        f'detail={detail}',
        f'device={_registration_device(request)}',
        f'acq={source}',
        f'campaign={campaign}',
    ))
    from app.pageview_middleware import record_product_interaction
    record_product_interaction(
        event,
        user_id=user_id,
        context=context,
        visitor_hash=_registration_funnel_identity(request),
        source='registration',
    )
    return True


@require_http_methods(['POST'])
@ratelimit(key='ip', rate='120/h', block=True)
def api_registration_interaction(request):
    """Accept allowlisted, value-free registration funnel events."""
    try:
        data = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, TypeError):
        return JsonResponse({'error': 'Invalid request.'}, status=400)
    event = str(data.get('event', '')).strip().lower()
    intent = str(data.get('intent', 'general')).strip().lower()
    method = str(data.get('method', 'none')).strip().lower()
    detail = str(data.get('detail', 'none')).strip().lower()
    if event not in _REGISTRATION_FUNNEL_EVENTS:
        return JsonResponse({'error': 'Unsupported event.'}, status=400)
    _record_registration_event(request, event, intent, method, detail)
    return JsonResponse({'success': True})


@require_http_methods(['POST'])
@ratelimit(key='ip', rate='180/h', block=True)
def api_onboarding_interaction(request):
    """Remember a guest's game and goal while recording value-free events."""
    try:
        data = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, TypeError):
        return JsonResponse({'error': 'Invalid request.'}, status=400)

    event = str(data.get('event') or '').strip().lower()
    if event not in _ONBOARDING_EVENTS:
        return JsonResponse({'error': 'Unsupported event.'}, status=400)

    intent = str(data.get('intent') or '').strip().lower()
    if intent not in _ONBOARDING_INTENTS:
        intent = ''
    destination = str(data.get('destination') or '').strip().lower()
    if destination not in _ONBOARDING_DESTINATIONS:
        destination = 'generic'
    game = _clean_onboarding_game(data.get('game'))
    next_url = safe_redirect_url(data.get('next') or '', default='')

    if event != 'onboarding_viewed' and game:
        previous = _active_onboarding_state(request)
        request.session['questlog_onboarding'] = {
            'game': game,
            'intent': intent or previous.get('intent', ''),
            'destination': destination,
            'next': next_url or previous.get('next', ''),
            'igdb_id': _clean_onboarding_id(
                data.get('igdb_id') or previous.get('igdb_id')
            ),
            'steam_app_id': _clean_onboarding_id(
                data.get('steam_app_id') or previous.get('steam_app_id')
            ),
            'selected_at': int(time.time()),
        }
        request.session.modified = True

    from app.pageview_middleware import record_product_interaction
    analytics_context = '|'.join((
        f'intent={intent or "none"}',
        f'destination={destination}',
        f'device={_registration_device(request)}',
    ))
    record_product_interaction(
        event,
        user_id=getattr(get_web_user(request), 'id', None),
        context=analytics_context,
        visitor_hash=_registration_funnel_identity(request),
        source='onboarding',
    )
    return JsonResponse({'success': True})


@ratelimit(key='ip', rate='5/h', method='POST', block=True)
@ratelimit(key='ip', rate='60/h', method='GET', block=True)
def ql_register(request):
    """Account registration - username + password via Django auth."""
    _capture_onboarding_query(request)
    if request.session.get('web_user_id') and get_web_user(request):
        onboarding_state = _active_onboarding_state(request)
        _save_onboarding_game(request.session.get('web_user_id'), onboarding_state)
        request.session.pop('questlog_onboarding', None)
        return redirect(safe_redirect_url(
            request.GET.get('next', '') or onboarding_state.get('next', ''),
            default='/my-questlog/',
        ))

    raw_next = (
        request.POST.get('next', '')
        if request.method == 'POST'
        else request.GET.get('next', '')
    )
    onboarding_state = _active_onboarding_state(request)
    requested_next = safe_redirect_url(raw_next, default='')
    if requested_next and onboarding_state.get('next'):
        requested_path = urllib.parse.urlparse(requested_next).path
        onboarding_path = urllib.parse.urlparse(onboarding_state['next']).path
        if requested_path != onboarding_path:
            request.session.pop('questlog_onboarding', None)
            onboarding_state = {}
    next_url = safe_redirect_url(raw_next or onboarding_state.get('next', ''))
    registration_context = {
        'fluxer_sso_available': bool(_FLUXER_CLIENT_ID and _FLUXER_CLIENT_SECRET),
        'next': next_url,
        'registration_intent': _registration_intent(next_url, onboarding_state),
        'onboarding_game': onboarding_state.get('game', ''),
        'onboarding_goal': onboarding_state.get('intent', ''),
        'onboarding_destination': onboarding_state.get('destination', ''),
    }
    registration_intent_key = registration_context['registration_intent']['key']
    _registration_funnel_source(request)

    # Check for invite code bypass (from ?invite=CODE query param on GET, or invite_code field on POST)
    if request.method == 'GET':
        invite_param = request.GET.get('invite', '').strip().upper()
    else:
        invite_param = request.POST.get('invite_code', '').strip().upper()
    invite_bypass = False
    if invite_param:
        with get_db_session() as db:
            pre_check = db.query(WebEarlyAccessCode).filter_by(
                code=invite_param, is_revoked=False
            ).filter(WebEarlyAccessCode.used_by_user_id == None).first()
            invite_bypass = bool(pre_check)

    with get_db_session() as db:
        cfg = db.query(WebSiteConfig).filter_by(key='logins_disabled').first()
        if cfg and cfg.value == '1' and not invite_bypass:
            return render(request, 'questlog_web/register.html', {
                **registration_context,
                'registrations_disabled': True,
            })

    # Capture referral code from URL on first GET so it survives form re-renders
    if request.method == 'GET' and request.GET.get('ref'):
        ref = request.GET['ref'].strip()[:16]
        if ref.isalnum() or all(c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-' for c in ref):
            request.session['pending_referral_code'] = ref

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        password2 = request.POST.get('password2', '')
        is_dev = request.POST.get('is_dev', '') == '1'
        dev_game_name = request.POST.get('dev_game_name', '').strip()[:200]
        dev_game_pitch = request.POST.get('dev_game_pitch', '').strip()[:1000]
        dev_game_link = request.POST.get('dev_game_link', '').strip()[:500]

        _record_registration_event(
            request, 'registration_submitted', registration_intent_key,
            method='email', detail='none',
        )

        errors = []
        failure_details = []

        # --- Anti-bot pre-checks (before any DB work) ---

        # 1. Honeypot: legitimate browsers leave this blank; bots fill every field
        if request.POST.get('website', ''):
            logger.warning(f"Honeypot triggered on registration from {_get_remote_ip(request)}")
            messages.success(request, "Account created! Check your email for a verification link.")
            return redirect('questlog_web_login')

        # 2. Timing: humans take >3 s to read and fill the form
        try:
            elapsed = int(time.time()) - int(request.POST.get('_ts', '0'))
            if 0 < elapsed < 3:
                logger.warning(f"Registration timing check failed ({elapsed}s) from {_get_remote_ip(request)}")
                errors.append("Form submitted too quickly. Please try again.")
                failure_details.append('submitted_too_quickly')
        except (ValueError, TypeError):
            pass  # Missing/malformed timestamp - don't block

        # 3. Cloudflare Turnstile
        if not _verify_turnstile(request.POST.get('cf-turnstile-response', ''), _get_remote_ip(request)):
            logger.warning(f"Turnstile failed on registration from {_get_remote_ip(request)}")
            errors.append("Security check failed. Please complete the challenge and try again.")
            failure_details.append('turnstile')

        # Bail early if any pre-check failed
        if errors:
            for failure_detail in dict.fromkeys(failure_details or ['security']):
                _record_registration_event(
                    request, 'registration_validation_failed',
                    registration_intent_key, method='email',
                    detail=failure_detail,
                )
            for err in errors:
                messages.error(request, err)
            return render(request, 'questlog_web/register.html', {
                **registration_context,
                'username': username, 'email': email,
                'turnstile_site_key': django_settings.TURNSTILE_SITE_KEY,
                'early_access_mode': getattr(django_settings, 'EARLY_ACCESS_ENABLED', False),
                'invite_code': request.POST.get('invite_code', ''),
                'is_dev': is_dev,
                'dev_game_name': dev_game_name,
                'dev_game_pitch': dev_game_pitch,
                'dev_game_link': dev_game_link,
            })

        # 4. Early access invite code gate
        _invite_code_obj = None
        _raw_invite = request.POST.get('invite_code', '').strip().upper()
        if getattr(django_settings, 'EARLY_ACCESS_ENABLED', False):
            if not _raw_invite:
                errors.append("An invite code is required during Early Access. Get one in our Discord community.")
                failure_details.append('invite')
            else:
                with get_db_session() as _idb:
                    _invite_code_obj = _idb.query(WebEarlyAccessCode).filter_by(
                        code=_raw_invite, is_revoked=False
                    ).filter(WebEarlyAccessCode.used_by_user_id == None).first()
                if not _invite_code_obj:
                    errors.append("That invite code is invalid or has already been used.")
                    failure_details.append('invite')
        elif _raw_invite:
            # Not in early access mode but user submitted a code - look it up to mark as used
            with get_db_session() as _idb:
                _invite_code_obj = _idb.query(WebEarlyAccessCode).filter_by(
                    code=_raw_invite, is_revoked=False
                ).filter(WebEarlyAccessCode.used_by_user_id == None).first()

        # Validation
        if not username:
            errors.append("Username is required.")
            failure_details.append('username')
        elif len(username) < 3 or len(username) > 30:
            errors.append("Username must be 3-30 characters.")
            failure_details.append('username')
        elif not re.match(r'^[a-zA-Z0-9_-]+$', username):
            errors.append("Username can only contain letters, numbers, hyphens, and underscores.")
            failure_details.append('username')
        elif username.lower() in _RESERVED_USERNAMES:
            errors.append("That username is not available.")
            failure_details.append('username')

        if not email:
            errors.append("Email is required.")
            failure_details.append('email')
        elif not (
            re.fullmatch(r'[^@\s]+@[^@\s]+', email)
            and '.' in email.partition('@')[2][1:-1]
        ):
            errors.append("Please enter a valid email address.")
            failure_details.append('email')
        elif email.split('@')[-1].lower() in _DISPOSABLE_EMAIL_DOMAINS:
            errors.append("Disposable email addresses are not allowed. Please use a real email.")
            failure_details.append('email')

        if not password:
            errors.append("Password is required.")
            failure_details.append('password')
        elif password != password2:
            errors.append("Passwords do not match.")
            failure_details.append('password_mismatch')

        if not errors:
            try:
                validate_password(password)
            except ValidationError as e:
                errors.extend(e.messages)
                failure_details.append('password_strength')

        if not errors and DjangoUser.objects.filter(username__iexact=username).exists():
            errors.append("That username is already taken.")
            failure_details.append('username')

        if not errors:
            with get_db_session() as db:
                restricted_email_user = (
                    _find_restricted_web_user_by_verified_email(db, email)
                )
            if restricted_email_user:
                # Keep the same anti-enumeration response as an existing email.
                messages.success(
                    request,
                    "Account created! Check your email for a verification link.",
                )
                return redirect('questlog_web_login')

        if not errors and DjangoUser.objects.filter(email__iexact=email).exists():
            # If the only existing account with this email is a passwordless Discord
            # OAuth stub (discord_ prefix, no password), clear its email so the new
            # QuestLog registration can proceed. These stubs have no web profile and
            # the user cannot log in with them anyway.
            existing = DjangoUser.objects.filter(email__iexact=email).first()
            if existing and not existing.password and existing.username.startswith('discord_'):
                existing.email = ''
                existing.save()
            else:
                # Anti-enumeration: do not reveal whether the email is already registered.
                messages.success(
                    request,
                    "Account created! Check your email for a verification link."
                )
                return redirect('questlog_web_login')

        if errors:
            for failure_detail in dict.fromkeys(failure_details or ['none']):
                _record_registration_event(
                    request, 'registration_validation_failed',
                    registration_intent_key, method='email',
                    detail=failure_detail,
                )
            for err in errors:
                messages.error(request, err)
            return render(request, 'questlog_web/register.html', {
                **registration_context,
                'username': username, 'email': email,
                'turnstile_site_key': django_settings.TURNSTILE_SITE_KEY,
                'early_access_mode': getattr(django_settings, 'EARLY_ACCESS_ENABLED', False),
                'invite_code': request.POST.get('invite_code', ''),
                'is_dev': is_dev,
                'dev_game_name': dev_game_name,
                'dev_game_pitch': dev_game_pitch,
                'dev_game_link': dev_game_link,
            })

        # Create account as active - email_verified=False in WebUser gates features.
        # Wrapped in atomic to prevent race condition between email uniqueness check and insert.
        try:
            with transaction.atomic():
                django_user = DjangoUser.objects.create_user(
                    username=username, email=email, password=password
                )
                # is_active=True so we can auto-login immediately after registration
                django_user.is_active = True
                django_user.save()
        except IntegrityError:
            # Another request registered this email/username between our check and insert.
            # Anti-enumeration: return same success message so attacker can't enumerate.
            messages.success(request, "Account created! Check your email for a verification link.")
            return redirect('questlog_web_login')

        with get_db_session() as db:
            now = int(time.time())
            user = WebUser(
                username=django_user.username,
                display_name=django_user.username,
                signup_method='email',
                email=email,
                email_verified=False,
                is_indie_dev=False,
                indie_dev_pending=is_dev,  # Flagged for admin approval, not auto-approved
                created_at=now,
                updated_at=now,
                last_login_at=now,
            )
            db.add(user)
            db.commit()
            db.refresh(user)

            # Mark early-access invite code as used
            if getattr(django_settings, 'EARLY_ACCESS_ENABLED', False) and _invite_code_obj:
                try:
                    code_in_session = db.query(WebEarlyAccessCode).filter_by(
                        id=_invite_code_obj.id, is_revoked=False
                    ).filter(WebEarlyAccessCode.used_by_user_id == None).first()
                    if code_in_session:
                        code_in_session.used_by_user_id = user.id
                        code_in_session.used_at = now
                        db.commit()
                        logger.info(f"Early access code {code_in_session.code} used by user {user.id}")
                except Exception as e:
                    logger.error(f"Failed to mark invite code as used: {e}")

            # Link pending referral if a valid invite code was stored in session
            ref_code = request.session.get('pending_referral_code', '').strip()
            if ref_code:
                referrer = db.query(WebUser).filter_by(invite_code=ref_code).first()
                if referrer and referrer.id != user.id:
                    referral = WebReferral(
                        referrer_id=referrer.id,
                        invited_user_id=user.id,
                        status='pending',
                        created_at=now,
                    )
                    db.add(referral)
                    db.commit()
                    logger.info(f"Referral recorded: referrer={referrer.id} invited={user.id}")

        # Store game info in session so it can be submitted after dev account is approved
        _new_game_slug = None
        if is_dev and dev_game_name:
            request.session['pending_dev_game'] = {
                'name': dev_game_name,
                'pitch': dev_game_pitch,
                'link': dev_game_link,
            }
            logger.info(f"Dev game info stored in session for pending approval: user {user.id}")

        verification_sent = _send_verification_email(request, django_user)

        # Auto-login immediately - email_verified=False banner will prompt them to verify
        discord_dashboard_session = _capture_discord_dashboard_session(request)
        django_login(request, django_user)
        _restore_discord_dashboard_session(request, discord_dashboard_session)
        request.session['web_user_id']       = user.id
        request.session['web_user_name']     = user.username
        request.session['web_user_avatar']   = user.avatar_url or ''
        request.session['web_user_is_admin'] = False
        _record_registration_event(
            request, 'registration_succeeded', registration_intent_key,
            method='email', detail='success', user_id=user.id,
        )
        _log_new_member(
            username=user.username,
            profile_url=(
                f"https://questlog.casual-heroes.com/u/{user.username}/"
            ),
            event='registered',
            method='email registration',
            user_id=user.id,
            email_verified=False,
            remote_ip=_get_remote_ip(request),
        )

        # Dev registrations: send them straight to their game draft page
        if is_dev:
            messages.info(request, "Your dev account application has been submitted. We'll review it shortly - you'll be able to submit your game once approved.")
            if not verification_sent:
                messages.error(
                    request,
                    "We could not send your verification email. Use Resend Verification Email from the sign-in page in a few minutes.",
                )
            return redirect('/ql/indie-heroes/')

        if not verification_sent:
            messages.error(
                request,
                "We could not send your verification email. Use Resend Verification Email from the sign-in page in a few minutes.",
            )
        messages.success(request, _onboarding_return_message(onboarding_state))
        _save_onboarding_game(user.id, onboarding_state)
        request.session.pop('questlog_onboarding', None)
        return redirect(next_url)

    return render(request, 'questlog_web/register.html', {
        **registration_context,
        'turnstile_site_key': django_settings.TURNSTILE_SITE_KEY,
        'early_access_mode': getattr(django_settings, 'EARLY_ACCESS_ENABLED', False),
        'invite_code': invite_param if invite_bypass else '',
    })


def verify_email(request, token):
    """Verify email from the link sent during registration."""
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=VERIFY_MAX_AGE)
    except signing.BadSignature:
        messages.error(request, "Invalid or expired verification link.")
        return redirect('questlog_web_login')

    user_id = data.get('uid')
    try:
        django_user = DjangoUser.objects.get(pk=user_id)
    except DjangoUser.DoesNotExist:
        messages.error(request, "Account not found.")
        return redirect('questlog_web_login')

    referrer_id_to_reward = None
    with get_db_session() as db:
        web_user = db.query(WebUser).filter_by(username=django_user.username).first()
        if not web_user:
            messages.error(request, "Account not found.")
            return redirect('questlog_web_login')

        if _web_user_restricted(web_user):
            request.session.flush()
            messages.error(request, "This account has been suspended.")
            return redirect('questlog_web_login')

        if web_user.email_verified:
            messages.info(request, "Your email is already verified.")
            if request.session.get('web_user_id'):
                return redirect('/')
            return redirect('questlog_web_login')

        web_user.email_verified = True
        web_user.updated_at = int(time.time())
        ensure_member_joined_post(db, web_user, created_at=web_user.updated_at)

        # Complete any pending referral for this user
        referral = db.query(WebReferral).filter_by(
            invited_user_id=web_user.id, status='pending'
        ).first()
        if referral:
            referral.status = 'completed'
            referral.completed_at = int(time.time())
            referrer = db.query(WebUser).filter_by(id=referral.referrer_id).first()
            if referrer:
                referrer.referral_count = (referrer.referral_count or 0) + 1
                referrer_id_to_reward = referrer.id

        db.commit()

    # Award HP outside the session (award_hero_points opens its own session)
    if referrer_id_to_reward:
        award_hero_points(referrer_id_to_reward, 'invite', ref_id=str(web_user.id))
        award_legacy(referrer_id_to_reward, 'referral_active', ref_id=str(web_user.id))
        logger.info(f"Referral completed: referrer={referrer_id_to_reward} new_user={web_user.id} +50 HP")

    # Staff audit log - new QuestLog signup (private channels only, never member-visible)
    if web_user:
        _log_new_member(
            username=web_user.username,
            profile_url=(
                f"https://questlog.casual-heroes.com/u/"
                f"{web_user.username}/"
            ),
            event='email_verified',
            method='email verification link',
            user_id=web_user.id,
            email_verified=True,
            remote_ip=_get_remote_ip(request),
        )

    # Clear pending verification state
    request.session.pop('pending_verification_uid', None)
    request.session.pop('pending_verification_email', None)
    request.session.pop('pending_referral_code', None)

    messages.success(request, "Email verified! Welcome to QuestLog.")
    # If already logged in, go straight to home; otherwise send to login
    if request.session.get('web_user_id'):
        return redirect('/')
    return redirect('questlog_web_login')


@ratelimit(key='ip', rate='5/h', block=True)
def resend_verification(request):
    """Resend verification email - works from login page or standalone."""
    if request.method == 'POST':
        # Session uid is set during registration; email is a fallback for the standalone form
        uid = request.session.get('pending_verification_uid')
        email = request.POST.get('email', '').strip().lower()

        django_user = None
        if uid:
            try:
                django_user = DjangoUser.objects.get(pk=uid)
            except DjangoUser.DoesNotExist:
                pass
        if not django_user and email:
            try:
                django_user = DjangoUser.objects.get(email__iexact=email)
            except DjangoUser.DoesNotExist:
                pass

        if django_user and not django_user.is_active:
            sent = _send_verification_email(request, django_user)
            request.session['pending_verification_uid'] = django_user.pk
            request.session['pending_verification_email'] = django_user.email
            if sent:
                messages.success(
                    request,
                    "Verification email resent. Check Spam or Junk if it is not in your inbox.",
                )
            else:
                messages.error(
                    request,
                    "We could not send the verification email. Please try again in a few minutes.",
                )
        else:
            messages.info(
                request,
                "If that account still needs verification, use the latest email we sent.",
            )
        return redirect('questlog_web_login')

    return render(request, 'questlog_web/resend_verification.html')


def check_email(request):
    """Post-registration page - check your email + resend button."""
    email = request.session.get('pending_verification_email', '')
    uid = request.session.get('pending_verification_uid')

    if not uid:
        return redirect('questlog_web_login')

    if request.method == 'POST':
        try:
            django_user = DjangoUser.objects.get(pk=uid)
            if not django_user.is_active:
                if _send_verification_email(request, django_user):
                    messages.success(
                        request,
                        "Verification email resent. Check Spam or Junk if it is not in your inbox.",
                    )
                else:
                    messages.error(
                        request,
                        "We could not send the verification email. Please try again in a few minutes.",
                    )
            else:
                messages.info(request, "Your account is already verified.")
                return redirect('questlog_web_login')
        except DjangoUser.DoesNotExist:
            pass
        return render(request, 'questlog_web/check_email.html', {'email': email})

    return render(request, 'questlog_web/check_email.html', {'email': email})


@require_http_methods(["POST"])
def logout(request):
    """Log out of QuestLog without discarding Discord dashboard identity."""
    # Drain any pending messages so they don't leak to the login page
    storage = messages.get_messages(request)
    for _ in storage:
        pass
    discord_dashboard_session = _capture_discord_dashboard_session(request)
    django_logout(request)
    _restore_discord_dashboard_session(request, discord_dashboard_session)
    for key in (
        'web_user_id', 'web_user_name', 'web_user_avatar',
        'web_user_is_admin',
    ):
        request.session.pop(key, None)
    messages.info(request, "You've been logged out.")
    return redirect('/')


# --- Steam linking (optional connection - unlocks game features) -------------

@web_login_required
def steam_link(request):
    """Start Steam OpenID so the user can link their Steam account."""
    state = secrets.token_urlsafe(32)
    callback_url = request.build_absolute_uri('/auth/steam/callback/')
    return_url = f'{callback_url}?{urllib.parse.urlencode({"state": state})}'
    realm      = request.build_absolute_uri('/').rstrip('/')
    request.session['ql_steam_link_state'] = state
    request.session['ql_steam_link_return_to'] = return_url
    request.session['ql_steam_link_started_at'] = int(time.time())
    return redirect(get_steam_login_url(return_url, realm))


@web_login_required
def steam_link_callback(request):
    """Verify Steam and attach the Steam ID to the existing QuestLog account."""
    expected_state = request.session.pop('ql_steam_link_state', '')
    expected_return_to = request.session.pop('ql_steam_link_return_to', '')
    started_at = request.session.pop('ql_steam_link_started_at', 0)
    received_state = request.GET.get('state', '')
    state_valid = bool(
        expected_state
        and received_state
        and hmac.compare_digest(received_state, expected_state)
        and expected_return_to
        and isinstance(started_at, int)
        and 0 <= int(time.time()) - started_at <= 600
    )
    if not state_valid:
        messages.error(request, "That Steam connection expired or was not started here. Please try again.")
        return redirect('questlog_web_settings')

    success, steam_id = verify_steam_login(
        request.GET.dict(), expected_return_to=expected_return_to,
    )
    if not success or not steam_id:
        messages.error(request, "Steam verification failed. Please try again.")
        return redirect('questlog_web_settings')

    profile = get_steam_user_profile(steam_id, STEAM_API_KEY) if STEAM_API_KEY else None

    with get_db_session() as db:
        existing = db.query(WebUser).filter(
            WebUser.steam_id == steam_id,
            WebUser.id != request.web_user.id,
        ).first()
        if existing:
            messages.error(request, "That Steam account is already linked to another QuestLog account.")  # One Steam ID per account
            return redirect('questlog_web_settings')

        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        user.steam_id          = steam_id
        user.steam_username    = profile.get('username')    if profile else None
        user.steam_avatar      = profile.get('avatar')      if profile else None
        user.steam_profile_url = profile.get('profile_url') if profile else None
        if profile and not user.avatar_url:
            user.avatar_url = profile.get('avatar')
        user.updated_at = int(time.time())
        db.flush()
        from .steam_activity_shared import record_link_generation
        record_link_generation(db, user.id, user.steam_id)
        db.commit()

    messages.success(request, "Steam account linked! Full QuestLog features are now unlocked.")
    return redirect('questlog_web_settings')


@require_http_methods(["POST"])
@web_login_required
def steam_unlink(request):
    """Remove the linked Steam account from the user's profile."""
    with get_db_session() as db:
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if not user or not user.steam_id:
            messages.error(request, "No Steam account is linked.")
            return redirect('questlog_web_settings')

        user.steam_id = None
        user.steam_username = None
        user.steam_avatar = None
        user.steam_profile_url = None
        user.show_playing_status = False
        user.announce_game_launches = False
        user.current_game = None
        user.current_game_appid = None
        user.current_game_started_at = None
        user.updated_at = int(time.time())
        db.flush()
        from .steam_activity_shared import record_link_generation
        record_link_generation(db, user.id, None)
        db.commit()

    messages.success(request, "Steam account disconnected.")
    return redirect('questlog_web_settings')


# ── Discord SSO: create-or-login with Discord ────────────────────────────────

def discord_sso(request):
    """Initiate Discord OAuth for account creation/login (no existing account required)."""
    if not _DISCORD_CLIENT_ID:
        messages.error(request, "Discord SSO is not configured.")
        return redirect('questlog_web_register')
    state = secrets.token_urlsafe(32)
    request.session['ql_discord_sso_state'] = state
    request.session['ql_discord_sso_ts'] = int(time.time())
    onboarding_state = _active_onboarding_state(request)
    next_url = safe_redirect_url(
        request.GET.get('next', '') or onboarding_state.get('next', ''),
        default='',
    )
    funnel_intent = _registration_intent(next_url, onboarding_state)['key']
    request.session['ql_discord_sso_intent'] = funnel_intent
    if next_url:
        request.session['ql_discord_sso_next'] = next_url
    request.session.modified = True
    request.session.save()
    params = urllib.parse.urlencode({
        'client_id':     _DISCORD_CLIENT_ID,
        'redirect_uri':  _DISCORD_REDIRECT_URI_SSO,
        'response_type': 'code',
        'scope':         'identify email',
        'state':         state,
    })
    return redirect(f"{_DISCORD_AUTH_URL}?{params}")


def discord_sso_callback(request):
    """Discord redirects here after SSO. Create account if needed, then log in."""
    error = request.GET.get('error')
    if error:
        messages.error(request, f"Discord authorisation failed: {error}")
        return redirect('questlog_web_register')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')
    stored_state = request.session.pop('ql_discord_sso_state', None)
    stored_ts    = request.session.pop('ql_discord_sso_ts', 0)
    next_url     = request.session.pop('ql_discord_sso_next', None)
    funnel_intent = request.session.pop('ql_discord_sso_intent', 'general')
    onboarding_state = _active_onboarding_state(request)

    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_register')
    if int(time.time()) - stored_ts > 600:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_register')
    if not code:
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_register')

    # Exchange code for token
    try:
        token_resp = _requests.post(_DISCORD_TOKEN_URL, data={
            'client_id':     _DISCORD_CLIENT_ID,
            'client_secret': _DISCORD_CLIENT_SECRET,
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  _DISCORD_REDIRECT_URI_SSO,
        }, headers={'Content-Type': 'application/x-www-form-urlencoded'}, timeout=10)
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token = token_data.get('access_token')
    except Exception as e:
        logger.error(f"discord_sso_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Discord. Please try again.")
        return redirect('questlog_web_register')

    # Get Discord user info
    try:
        user_resp = _requests.get(f"{_DISCORD_API}/users/@me",
                                   headers={'Authorization': f'Bearer {access_token}'},
                                   timeout=10)
        user_resp.raise_for_status()
        discord_data = user_resp.json()
    except Exception as e:
        logger.error(f"discord_sso_callback: user fetch failed: {e}")
        messages.error(request, "Failed to retrieve Discord profile. Please try again.")
        return redirect('questlog_web_register')

    discord_id       = str(discord_data.get('id', ''))
    discord_username = discord_data.get('global_name') or discord_data.get('username', '')
    discord_email    = discord_data.get('email', '')
    avatar_hash      = discord_data.get('avatar', '')
    if not discord_id:
        messages.error(request, "Could not read Discord ID. Please try again.")
        return redirect('questlog_web_register')

    avatar_url = None
    if avatar_hash:
        ext = 'gif' if avatar_hash.startswith('a_') else 'png'
        avatar_url = f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.{ext}?size=256"

    now = int(time.time())

    with get_db_session() as db:
        assessment = assess_discord_identity(
            discord_data,
            now=now,
            moderation_reasons=moderation_reasons_for(db, discord_id),
        )

        # 1. Existing account linked to this Discord ID - just log in
        existing = db.query(WebUser).filter_by(discord_id=discord_id).first()
        if existing:
            if _web_user_restricted(existing):
                return _restricted_sso_response(request)
            _store_discord_oauth_tokens(existing, token_data)
            if existing.discord_protection_status in BLOCKED_STATUSES:
                # A shell account denied at creation must pass before access.
                apply_discord_assessment(existing, assessment)
            elif existing.discord_protection_status != 'exempt':
                # Members who existed before this policy are never restricted.
                grandfather_discord_user(existing, assessment)
            db.commit()
            effective_approval = existing.discord_protection_status not in BLOCKED_STATUSES
            if effective_approval:
                _finalize_discord_connection(
                    existing.id, discord_id, 'discord_sso_existing'
                )
            login_next = (
                (safe_redirect_url(next_url) or '/discover/')
                if effective_approval
                else '/account-protection/'
            )
            if _sso_login(
                request,
                existing,
                next_url=login_next,
                method='discord_sso',
            ) == '2fa_pending':
                return redirect('questlog_web_2fa_verify')
            if not effective_approval:
                messages.error(request, "This Discord account does not meet QuestLog's account protection requirements.")
                return redirect('questlog_web_discord_protection')
            messages.success(request, f"Welcome back, {existing.display_name or existing.username}!")
            _save_onboarding_game(existing.id, onboarding_state)
            request.session.pop('questlog_onboarding', None)
            return redirect(safe_redirect_url(next_url) or '/discover/')

        if (
            discord_email
            and discord_data.get('verified') is True
            and _find_restricted_web_user_by_verified_email(db, discord_email)
        ):
            return _restricted_sso_response(request)

        # 2. No Discord-linked account - check if email matches an existing account
        if discord_email and discord_data.get('verified') is True:
            email_match = _find_web_user_by_verified_email(db, discord_email)
            if email_match:
                if _web_user_restricted(email_match):
                    return _restricted_sso_response(request)
                # Merge: link Discord to their existing account
                email_match.discord_id       = discord_id
                email_match.discord_username = discord_username
                email_match.updated_at       = now
                if avatar_url and not email_match.avatar_url:
                    email_match.avatar_url = avatar_url
                _store_discord_oauth_tokens(email_match, token_data)
                grandfather_discord_user(email_match, assessment)
                db.commit()
                effective_approval = True
                if effective_approval:
                    _finalize_discord_connection(
                        email_match.id, discord_id, 'discord_sso_email_match'
                    )
                if _sso_login(
                    request,
                    email_match,
                    next_url=safe_redirect_url(next_url) or '/discover/',
                    method='discord_sso',
                ) == '2fa_pending':
                    return redirect('questlog_web_2fa_verify')
                if not effective_approval:
                    messages.error(request, "This Discord account does not meet QuestLog's account protection requirements.")
                    return redirect('questlog_web_discord_protection')
                messages.success(request, f"Welcome back, {email_match.display_name or email_match.username}! Your Discord account has been linked.")
                _save_onboarding_game(email_match.id, onboarding_state)
                request.session.pop('questlog_onboarding', None)
                return redirect(safe_redirect_url(next_url) or '/discover/')

        # 3. Brand new user - create account
        # Store a hint in session so they can link their old account later from Settings
        request.session['sso_new_account_hint'] = 'discord'
        base = re.sub(r'[^a-zA-Z0-9_-]', '', discord_username)[:20] or 'gamer'
        username = _unique_username(db, base)

        try:
            with transaction.atomic():
                django_user = DjangoUser.objects.create_user(
                    username=username,
                    email=discord_email or f"{discord_id}@discord.sso",
                    password=secrets.token_urlsafe(32),
                )
        except IntegrityError:
            username = _unique_username(db, base + str(int(time.time()))[-4:])
            django_user = DjangoUser.objects.create_user(
                username=username,
                email=f"{discord_id}@discord.sso",
                password=secrets.token_urlsafe(32),
            )

        user = WebUser(
            username=django_user.username,
            display_name=discord_username or django_user.username,
            signup_method='discord',
            email=discord_email or '',
            email_verified=assessment.email_verified is True,
            discord_id=discord_id,
            discord_username=discord_username,
            avatar_url=avatar_url,
            created_at=now,
            updated_at=now,
            last_login_at=now,
        )
        _store_discord_oauth_tokens(user, token_data)
        apply_discord_assessment(user, assessment)
        db.add(user)
        db.commit()
        db.refresh(user)
        if assessment.approved:
            ensure_member_joined_post(db, user, created_at=now)
            db.commit()
            _finalize_discord_connection(
                user.id, discord_id, 'discord_sso_new_account'
            )
        if _sso_login(
            request,
            user,
            next_url=safe_redirect_url(next_url) or '/discover/',
            method='discord_sso',
        ) == '2fa_pending':
            return redirect('questlog_web_2fa_verify')

    _log_new_member(
        username=user.username,
        profile_url=(
            f"https://questlog.casual-heroes.com/u/{user.username}/"
        ),
        event=(
            'discord_joined' if assessment.approved
            else 'discord_restricted'
        ),
        method='Discord SSO',
        user_id=user.id,
        email_verified=assessment.email_verified,
        remote_ip=_get_remote_ip(request),
        protection_status=(
            'approved' if assessment.approved else 'restricted'
        ),
        risk_reasons=assessment.reasons,
    )

    if not assessment.approved:
        messages.error(request, "This Discord account does not meet QuestLog's account protection requirements. You can review the result and appeal.")
        return redirect('questlog_web_discord_protection')

    _record_registration_event(
        request, 'registration_succeeded', funnel_intent,
        method='discord', detail='success', user_id=user.id,
    )

    messages.success(request, f"Welcome to QuestLog, {discord_username}! Your account has been created.")
    if onboarding_state:
        messages.info(request, _onboarding_return_message(onboarding_state))
        _save_onboarding_game(user.id, onboarding_state)
        request.session.pop('questlog_onboarding', None)
    messages.info(request, "Already had an account with a different email? Sign in with that account then link Discord in Settings to merge them.")
    return redirect(safe_redirect_url(next_url) or '/discover/')


# ── Fluxer SSO: create-or-login with Fluxer ──────────────────────────────────

def fluxer_sso(request):
    """Initiate Fluxer OAuth for account creation/login."""
    if not _FLUXER_CLIENT_ID:
        messages.error(request, "Fluxer SSO is not configured.")
        return redirect('questlog_web_register')
    state = secrets.token_urlsafe(32)
    request.session['ql_fluxer_sso_state'] = state
    request.session['ql_fluxer_sso_ts'] = int(time.time())
    onboarding_state = _active_onboarding_state(request)
    next_url = safe_redirect_url(
        request.GET.get('next', '') or onboarding_state.get('next', ''),
        default='',
    )
    request.session['ql_fluxer_sso_intent'] = _registration_intent(next_url, onboarding_state)['key']
    request.session.pop('ql_fluxer_sso_next', None)
    if next_url:
        request.session['ql_fluxer_sso_next'] = next_url
    request.session.modified = True
    request.session.save()
    params = urllib.parse.urlencode({
        'client_id':     _FLUXER_CLIENT_ID,
        'redirect_uri':  _FLUXER_REDIRECT_URI_SSO,
        'response_type': 'code',
        'scope':         'identify email',
        'state':         state,
    })
    return redirect(f"{_FLUXER_AUTH_URL}?{params}")


def fluxer_sso_callback(request):
    """Fluxer redirects here after SSO. Create account if needed, then log in."""
    error = request.GET.get('error')
    if error:
        messages.error(request, f"Fluxer authorisation failed: {error}")
        return redirect('questlog_web_register')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')
    stored_state = request.session.pop('ql_fluxer_sso_state', None)
    stored_ts    = request.session.pop('ql_fluxer_sso_ts', 0)
    next_url     = request.session.pop('ql_fluxer_sso_next', None)
    funnel_intent = request.session.pop('ql_fluxer_sso_intent', 'general')
    onboarding_state = _active_onboarding_state(request)

    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_register')
    if int(time.time()) - stored_ts > 600:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_register')
    if not code:
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_register')

    try:
        token_resp = _requests.post(_FLUXER_TOKEN_URL, data={
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  _FLUXER_REDIRECT_URI_SSO,
            'client_id':     _FLUXER_CLIENT_ID,
            'client_secret': _FLUXER_CLIENT_SECRET,
        }, timeout=10)
        token_resp.raise_for_status()
        access_token = token_resp.json().get('access_token')
    except Exception as e:
        logger.error(f"fluxer_sso_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Fluxer. Please try again.")
        return redirect('questlog_web_register')

    try:
        user_resp = _requests.get(_FLUXER_USERINFO_URL,
                                   headers={'Authorization': f'Bearer {access_token}'},
                                   timeout=10)
        user_resp.raise_for_status()
        fluxer_data = user_resp.json()
    except Exception as e:
        logger.error(f"fluxer_sso_callback: user info fetch failed: {e}")
        messages.error(request, "Failed to retrieve Fluxer profile. Please try again.")
        return redirect('questlog_web_register')

    fluxer_id       = str(fluxer_data.get('id', ''))
    fluxer_username = fluxer_data.get('global_name') or fluxer_data.get('username', '')
    fluxer_email    = fluxer_data.get('email', '')
    avatar_url      = fluxer_data.get('avatar_url') or fluxer_data.get('avatar')

    if not fluxer_id:
        messages.error(request, "Could not read Fluxer ID. Please try again.")
        return redirect('questlog_web_register')

    now = int(time.time())
    with get_db_session() as db:
        # 1. Existing account linked to this Fluxer ID - just log in
        existing = db.query(WebUser).filter_by(fluxer_id=fluxer_id).first()
        if existing:
            if _web_user_restricted(existing):
                return _restricted_sso_response(request)
            _save_onboarding_game(existing.id, onboarding_state)
            request.session.pop('questlog_onboarding', None)
            if _sso_login(
                request,
                existing,
                next_url=safe_redirect_url(next_url) or '/discover/',
                method='fluxer_sso',
            ) == '2fa_pending':
                return redirect('questlog_web_2fa_verify')
            messages.success(request, f"Welcome back, {existing.display_name or existing.username}!")
            return redirect(safe_redirect_url(next_url) or '/discover/')

        # 2. Email matches existing account - merge
        fluxer_email_verified = _fluxer_email_verified(fluxer_data)
        if (
            fluxer_email
            and fluxer_email_verified
            and _find_restricted_web_user_by_verified_email(db, fluxer_email)
        ):
            return _restricted_sso_response(request)
        if fluxer_email and fluxer_email_verified:
            email_match = _find_web_user_by_verified_email(db, fluxer_email)
            if email_match:
                if _web_user_restricted(email_match):
                    return _restricted_sso_response(request)
                email_match.fluxer_id       = fluxer_id
                email_match.fluxer_username = fluxer_username
                email_match.updated_at      = now
                if avatar_url and not email_match.avatar_url:
                    email_match.avatar_url = avatar_url
                db.commit()
                _save_onboarding_game(email_match.id, onboarding_state)
                request.session.pop('questlog_onboarding', None)
                if _sso_login(
                    request,
                    email_match,
                    next_url=safe_redirect_url(next_url) or '/discover/',
                    method='fluxer_sso',
                ) == '2fa_pending':
                    return redirect('questlog_web_2fa_verify')
                messages.success(request, f"Welcome back, {email_match.display_name or email_match.username}! Your Fluxer account has been linked.")
                return redirect(safe_redirect_url(next_url) or '/discover/')

        # New Fluxer signups must respect the site's registration gates.
        config = db.query(WebSiteConfig).filter_by(key='logins_disabled').first()
        if (config and config.value == '1') or getattr(django_settings, 'EARLY_ACCESS_ENABLED', False):
            messages.error(request, "Account creation currently requires an invite. Use the email form to enter your code.")
            return redirect('questlog_web_register')
        request.session['sso_new_account_hint'] = 'fluxer'
        base = re.sub(r'[^a-zA-Z0-9_-]', '', fluxer_username)[:20] or 'gamer'
        username = _unique_username(db, base)

        try:
            with transaction.atomic():
                django_user = DjangoUser.objects.create_user(
                    username=username,
                    email=fluxer_email or f"{fluxer_id}@fluxer.sso",
                    password=secrets.token_urlsafe(32),
                )
        except IntegrityError:
            username = _unique_username(db, base + str(int(time.time()))[-4:])
            django_user = DjangoUser.objects.create_user(
                username=username,
                email=f"{fluxer_id}@fluxer.sso",
                password=secrets.token_urlsafe(32),
            )

        user = WebUser(
            username=django_user.username,
            display_name=fluxer_username or django_user.username,
            signup_method='fluxer',
            email=fluxer_email or '',
            email_verified=bool(fluxer_email and fluxer_email_verified),
            fluxer_id=fluxer_id,
            fluxer_username=fluxer_username,
            avatar_url=avatar_url,
            created_at=now,
            updated_at=now,
            last_login_at=now,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        ensure_member_joined_post(db, user, created_at=now)
        db.commit()
        _save_onboarding_game(user.id, onboarding_state)
        request.session.pop('questlog_onboarding', None)
        if _sso_login(
            request,
            user,
            next_url=safe_redirect_url(next_url) or '/discover/',
            method='fluxer_sso',
        ) == '2fa_pending':
            return redirect('questlog_web_2fa_verify')

    _record_registration_event(
        request, 'registration_succeeded', funnel_intent,
        method='fluxer', detail='success', user_id=user.id,
    )
    _log_new_member(
        username=user.username,
        profile_url=(
            f"https://questlog.casual-heroes.com/u/{user.username}/"
        ),
        event='fluxer_joined',
        method='Fluxer SSO',
        user_id=user.id,
        email_verified=bool(user.email_verified),
        remote_ip=_get_remote_ip(request),
    )

    messages.success(request, f"Welcome to QuestLog, {fluxer_username}! Your account has been created.")
    messages.info(request, "Already had an account with a different email? Sign in with that account then link Fluxer in Settings to merge them.")
    return redirect(safe_redirect_url(next_url) or '/discover/')


def _unique_username(db, base):
    """Generate a unique username, appending numbers if needed."""
    candidate = base[:28]
    for i in range(1, 1000):
        exists = db.query(WebUser).filter_by(username=candidate).first()
        if not exists:
            return candidate
        candidate = f"{base[:24]}{i}"
    return f"{base[:20]}{int(time.time())}"


def _fluxer_email_verified(userinfo):
    """Accept only an explicit boolean provider assertion."""
    return (
        userinfo.get('verified') is True
        or userinfo.get('email_verified') is True
    )


def _find_web_user_by_verified_email(db, email):
    """Return one unambiguous WebUser for a provider-verified Django email.

    WebUser.email is an encrypted Python property and cannot be queried safely.
    Django's auth record is the canonical email lookup for SSO account matching.
    """
    normalized = email.strip().lower()
    usernames = list(
        DjangoUser.objects.filter(email__iexact=normalized).order_by('id')
        .values_list('username', flat=True)[:2]
    )
    if len(usernames) != 1:
        return None
    web_user = db.query(WebUser).filter_by(username=usernames[0]).first()
    if not web_user or not web_user.email_verified:
        return None
    if (web_user.email or '').strip().lower() != normalized:
        return None
    return web_user


def _web_user_restricted(web_user):
    return bool(
        web_user
        and (web_user.is_banned or web_user.is_disabled)
    )


def _find_restricted_web_user_by_verified_email(db, email):
    """Match a provider-verified email against every restricted account."""
    normalized = str(email or '').strip().lower()
    if not normalized:
        return None
    candidates = db.query(WebUser).filter(or_(
        WebUser.is_banned.is_(True),
        WebUser.is_disabled.is_(True),
    )).all()
    for candidate in candidates:
        if (
            candidate.email_verified
            and (candidate.email or '').strip().lower() == normalized
        ):
            return candidate
    return None


def _restricted_sso_response(request):
    """Clear every shared-session identity after a restricted SSO attempt."""
    django_logout(request)
    messages.error(request, "This account has been suspended.")
    return redirect('questlog_web_login')


def _sso_login(request, web_user, *, next_url='/discover/', method='sso'):
    """Finish SSO login, or stage the account's required TOTP challenge."""
    if _web_user_restricted(web_user):
        django_logout(request)
        return 'restricted'

    with get_db_session() as db:
        totp = db.query(WebUserTOTP).filter_by(
            user_id=web_user.id,
            is_enabled=True,
        ).first()

    if totp:
        # SSO proves only the primary factor. Clear any existing QuestLog/Django
        # identity before staging the same second-factor flow used by passwords.
        discord_dashboard_session = _capture_discord_dashboard_session(request)
        django_logout(request)
        _restore_discord_dashboard_session(request, discord_dashboard_session)
        request.session['web_2fa_pending_user_id'] = web_user.id
        request.session['web_2fa_pending_is_admin'] = bool(web_user.is_admin)
        request.session['web_2fa_pending_next'] = safe_redirect_url(next_url)
        request.session['web_2fa_pending_method'] = str(method)[:32]
        request.session.modified = True
        return '2fa_pending'

    discord_dashboard_session = _capture_discord_dashboard_session(request)
    try:
        django_user = DjangoUser.objects.get(username=web_user.username)
        auth.login(request, django_user)
    except DjangoUser.DoesNotExist:
        pass
    _restore_discord_dashboard_session(request, discord_dashboard_session)
    request.session['web_user_id']       = web_user.id
    request.session['web_user_name']     = web_user.username
    request.session['web_user_avatar']   = web_user.avatar_url or ''
    request.session['web_user_is_admin'] = web_user.is_admin or False
    with get_db_session() as db:
        web_user.last_login_at = int(time.time())
        db.merge(web_user)
        db.commit()
    return 'complete'


def _discord_progress_totals(
    current_xp, current_hp, guild_rows, migrated_guild_ids=()
):
    """Return the lossless unified balances for an unmerged Discord member."""
    current_xp = max(0, int(current_xp or 0))
    current_hp = max(0, int(current_hp or 0))
    if not guild_rows:
        return current_xp, current_hp
    discord_xp = max(int(row[1] or 0) for row in guild_rows)
    migrated_guild_ids = {str(value) for value in migrated_guild_ids}
    discord_hp = sum(
        max(0, int(row[2] or 0))
        for row in guild_rows
        if str(row[0]) not in migrated_guild_ids
    )
    # XP is a shared lifetime total, so take the highest source instead of
    # adding two balances that may contain the same Discord activity. Hero
    # Tokens are a spendable balance; preserve them before zeroing the legacy
    # rows even when QuestLog happens to have the higher XP value.
    return max(current_xp, discord_xp), current_hp + discord_hp


def _merge_discord_progress(web_user_id, discord_id):
    """Move one Discord member's legacy balance into canonical QuestLog state.

    The legacy rows are cleared in the same transaction, making this safe to
    call after every Discord SSO/login/link. A second call has nothing left to
    import and cannot duplicate XP or Hero Points.
    """
    discord_id = int(discord_id)
    now = int(time.time())
    with get_db_session() as db:
        user = (
            db.query(WebUser)
            .filter_by(id=int(web_user_id))
            .with_for_update()
            .first()
        )
        if not user:
            return {'merged': False, 'reason': 'user_not_found'}

        guild_rows = db.execute(sa_text(
            "SELECT gm.guild_id, gm.xp, gm.hero_tokens, gm.message_count, "
            "       gm.voice_minutes, gm.reaction_count, gm.media_count, gm.last_active "
            "FROM guild_members gm "
            "JOIN web_communities wc ON wc.platform='discord' "
            "    AND CAST(wc.platform_id AS UNSIGNED) = gm.guild_id "
            "    AND wc.site_xp_to_guild=1 AND wc.network_status='approved' "
            "    AND wc.is_active=1 "
            "WHERE gm.user_id=:did AND (gm.xp > 0 OR gm.hero_tokens > 0)"
        ), {'did': discord_id}).fetchall()
        if not guild_rows:
            return {
                'merged': False,
                'reason': 'no_unified_discord_balance',
                'web_xp': int(user.web_xp or 0),
                'web_level': int(user.web_level or 1),
                'hero_points': int(user.hero_points or 0),
            }

        migrated_guild_ids = {
            str(row[0]) for row in db.execute(sa_text(
                "SELECT guild_id FROM web_unified_leaderboard "
                "WHERE user_id=:user_id AND platform='discord'"
            ), {'user_id': user.id}).fetchall()
        }

        old_xp = int(user.web_xp or 0)
        old_hp = int(user.hero_points or 0)
        new_xp, new_hp = _discord_progress_totals(
            old_xp, old_hp, guild_rows, migrated_guild_ids
        )
        new_level = _get_level_for_xp(new_xp, db)
        imported_xp = max(0, new_xp - old_xp)
        imported_hp = max(0, new_hp - old_hp)

        user.web_xp = new_xp
        user.web_level = new_level
        user.hero_points = new_hp
        user.updated_at = now

        if imported_xp:
            db.add(WebXpEvent(
                user_id=user.id,
                action_type='discord_progress_migration',
                xp=imported_xp,
                source='discord',
                ref_id=f'migrate_{discord_id}',
                created_at=now,
            ))
        if imported_hp:
            db.add(WebHeroPointEvent(
                user_id=user.id,
                action_type='discord_token_migration',
                points=imported_hp,
                source='discord',
                ref_id=f'migrate_{discord_id}',
                created_at=now,
            ))

        for row in guild_rows:
            guild_id = int(row[0])
            db.execute(sa_text("""
                INSERT INTO web_unified_leaderboard
                    (user_id, guild_id, platform, messages, voice_mins, reactions,
                     media_count, xp_total, last_active, updated_at)
                VALUES
                    (:uid, :gid, 'discord', :messages, :voice, :reactions,
                     :media, :xp, :last_active, :now)
                ON DUPLICATE KEY UPDATE
                    messages=:messages, voice_mins=:voice, reactions=:reactions,
                    media_count=:media, xp_total=:xp,
                    last_active=:last_active, updated_at=:now
            """), {
                'uid': user.id,
                'gid': str(guild_id),
                'messages': int(row[3] or 0),
                'voice': int(row[4] or 0),
                'reactions': int(row[5] or 0),
                'media': int(row[6] or 0),
                'xp': new_xp,
                'last_active': int(row[7] or now),
                'now': now,
            })
            db.execute(sa_text(
                "UPDATE guild_members SET xp=0,level=1,hero_tokens=0 "
                "WHERE guild_id=:guild_id AND user_id=:discord_id"
            ), {'guild_id': guild_id, 'discord_id': discord_id})

        db.commit()
        result = {
            'merged': True,
            'web_xp': new_xp,
            'web_level': new_level,
            'hero_points': new_hp,
            'imported_xp': imported_xp,
            'imported_hero_points': imported_hp,
            'guilds': len(guild_rows),
        }
        logger.info(
            "Discord progress merged for QuestLog user %s: xp=%s level=%s hp=%s",
            user.id,
            new_xp,
            new_level,
            new_hp,
        )
        return result


def _finalize_discord_connection(web_user_id, discord_id, context):
    """Run non-blocking progress and community migration for every OAuth path."""
    result = None
    try:
        result = _merge_discord_progress(web_user_id, discord_id)
    except Exception as error:
        logger.error(
            "%s: Discord progress merge failed for user %s: %s",
            context,
            web_user_id,
            error,
            exc_info=True,
        )
    try:
        with get_db_session() as db:
            _sync_community_memberships(
                db, web_user_id, 'discord', str(discord_id)
            )
    except Exception as error:
        logger.error(
            "%s: Discord community sync failed for user %s: %s",
            context,
            web_user_id,
            error,
        )
    return result


# --- Discord linking (optional - connects Discord identity to QuestLog account) ---

@web_login_required
def discord_link(request):
    """Start Discord OAuth2 to link a Discord account to the current QuestLog user."""
    if not _DISCORD_CLIENT_ID or not _DISCORD_REDIRECT_URI_QL:
        messages.error(request, "Discord linking is not configured on this server.")
        return redirect('questlog_web_profile')

    state = secrets.token_urlsafe(32)
    request.session['ql_discord_link_state'] = state
    request.session['ql_discord_link_ts']    = int(time.time())

    from urllib.parse import urlencode
    params = {
        'client_id':     _DISCORD_CLIENT_ID,
        'redirect_uri':  _DISCORD_REDIRECT_URI_QL,
        'response_type': 'code',
        'scope':         'identify email guilds',
        'state':         state,
    }
    return redirect(f"{_DISCORD_AUTH_URL}?{urlencode(params)}")


def _sync_community_memberships(db, web_user_id, platform, platform_user_id):
    """Add user to web_community_members for every active community on `platform`
    where platform_user_id appears as a current member in the platform's member table.
    Called after Discord/Fluxer account link. Non-fatal - exceptions are logged only.
    """
    try:
        now = int(time.time())
        if platform == 'discord':
            # Include the platform join date so the ticker doesn't show stale members as new
            rows = db.execute(sa_text("""
                SELECT wc.id, COALESCE(gm.first_seen, :now) AS platform_joined,
                       COALESCE(wc.community_group_id, wc.id) AS group_id
                FROM web_communities wc
                JOIN guild_members gm
                  ON CAST(wc.platform_id AS UNSIGNED) = gm.guild_id
                  AND gm.user_id = :uid AND gm.left_at IS NULL
                WHERE wc.platform = 'discord' AND wc.is_active = 1
            """), {'uid': int(platform_user_id), 'now': now}).fetchall()
        elif platform == 'fluxer':
            rows = db.execute(sa_text("""
                SELECT wc.id, COALESCE(fm.joined_at, :now) AS platform_joined,
                       COALESCE(wc.community_group_id, wc.id) AS group_id
                FROM web_communities wc
                JOIN web_fluxer_members fm
                  ON CAST(wc.platform_id AS UNSIGNED) = fm.guild_id
                  AND fm.user_id = :uid AND fm.left_at IS NULL
                WHERE wc.platform = 'fluxer' AND wc.is_active = 1
            """), {'uid': int(platform_user_id), 'now': now}).fetchall()
        else:
            return

        from app.communities_social.group_access import GroupUserPolicy, schema_ready

        removed = {group_id for (group_id,) in db.query(GroupUserPolicy.group_id).filter_by(
            user_id=web_user_id, removed=True,
        )} if rows and schema_ready(db) else set()
        community_ids = [(row[0], row[1]) for row in rows if row[2] not in removed]
        for cid, platform_joined in community_ids:
            # Use the real platform join date - prevents stale members showing as new in the ticker
            db.execute(sa_text("""
                INSERT IGNORE INTO web_community_members (user_id, community_id, role, joined_at)
                VALUES (:uid, :cid, 'member', :joined)
            """), {'uid': web_user_id, 'cid': cid, 'joined': int(platform_joined)})

        if community_ids:
            db.commit()
            logger.info(f"_sync_community_memberships: added user {web_user_id} to {len(community_ids)} {platform} communities")

    except Exception as e:
        logger.error(f"_sync_community_memberships failed for user {web_user_id} platform={platform}: {e}")


def _remove_community_memberships(db, web_user_id, platform):
    """Remove user from web_community_members for all communities on `platform`.
    Called on Discord/Fluxer account unlink.
    """
    try:
        from app.communities_social.group_access import schema_ready

        source_filter = """
          AND NOT EXISTS (
              SELECT 1 FROM web_group_access_user_policy p
              WHERE p.group_id = COALESCE(wc.community_group_id, wc.id)
                AND p.user_id = :uid AND p.managed_membership = 1
          )
        """ if schema_ready(db) else ''
        db.execute(sa_text("""
            DELETE wcm FROM web_community_members wcm
            JOIN web_communities wc ON wc.id = wcm.community_id
            WHERE wcm.user_id = :uid AND wc.platform = :plat AND wc.is_active = 1
              AND wcm.role NOT IN ('owner', 'admin', 'moderator', 'officer', 'recruiter')
        """ + source_filter), {'uid': web_user_id, 'plat': platform})
        db.commit()
        logger.info(f"_remove_community_memberships: removed user {web_user_id} from {platform} communities")
    except Exception as e:
        logger.error(f"_remove_community_memberships failed for user {web_user_id} platform={platform}: {e}")


@web_login_required
@ratelimit(key='ip', rate='10/h', block=True)
def discord_link_callback(request):
    """Discord redirects here after the user authorises. Save discord_id to WebUser."""
    error = request.GET.get('error')
    if error:
        messages.error(request, f"Discord authorisation failed: {error}")
        return redirect('questlog_web_profile')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')

    stored_state = request.session.pop('ql_discord_link_state', None)
    stored_ts    = request.session.pop('ql_discord_link_ts', 0)

    # CSRF state check - timing-safe comparison to prevent oracle attacks
    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_profile')

    # Expire after 10 minutes
    if int(time.time()) - stored_ts > 600:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_profile')

    if not code:
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_profile')

    # Exchange code for access token
    try:
        token_resp = _requests.post(_DISCORD_TOKEN_URL, data={
            'client_id':     _DISCORD_CLIENT_ID,
            'client_secret': _DISCORD_CLIENT_SECRET,
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  _DISCORD_REDIRECT_URI_QL,
        }, headers={'Content-Type': 'application/x-www-form-urlencoded'}, timeout=10)
        token_resp.raise_for_status()
        token_data     = token_resp.json()
        access_token   = token_data.get('access_token')
    except Exception as e:
        logger.error(f"discord_link_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Discord. Please try again.")
        return redirect('questlog_web_profile')

    try:
        user_resp = _requests.get(f"{_DISCORD_API}/users/@me",
                                   headers={'Authorization': f'Bearer {access_token}'},
                                   timeout=10)
        user_resp.raise_for_status()
        discord_data = user_resp.json()
    except Exception as e:
        logger.error(f"discord_link_callback: user fetch failed: {e}")
        messages.error(request, "Failed to retrieve Discord profile. Please try again.")
        return redirect('questlog_web_profile')

    discord_id       = str(discord_data.get('id', ''))
    discord_username = discord_data.get('global_name') or discord_data.get('username', '')
    avatar_hash      = discord_data.get('avatar', '')

    if not discord_id:
        messages.error(request, "Could not read Discord ID. Please try again.")
        return redirect('questlog_web_profile')

    # Build CDN avatar URL
    if avatar_hash:
        ext = 'gif' if avatar_hash.startswith('a_') else 'png'
        discord_avatar_url = f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.{ext}?size=256"
    else:
        discord_avatar_url = f"https://cdn.discordapp.com/embed/avatars/{int(discord_id) % 5}.png"

    with get_db_session() as db:
        assessment = assess_discord_identity(
            discord_data,
            moderation_reasons=moderation_reasons_for(db, discord_id),
        )
        # One Discord account per QuestLog account
        existing = db.query(WebUser).filter(
            WebUser.discord_id == discord_id,
            WebUser.id != request.web_user.id,
        ).first()
        if existing:
            messages.error(request, "That Discord account is already linked to another QuestLog account.")
            return redirect('questlog_web_profile')

        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        user.discord_id       = discord_id
        user.discord_username = discord_username
        user.updated_at       = int(time.time())
        _store_discord_oauth_tokens(user, token_data)
        # Linking an identity does not create a new QuestLog member, so the
        # new-account policy must not retroactively restrict this account.
        grandfather_discord_user(user, assessment)
        db.commit()
        web_user_id = user.id

    _finalize_discord_connection(web_user_id, discord_id, 'discord_link')

    # Redirect to profile so the user sees Connected status and My Servers
    from django.http import HttpResponseRedirect
    from django.urls import reverse
    return HttpResponseRedirect(reverse('questlog_web_profile') + '?linked=discord')


@require_http_methods(["POST"])
@web_login_required
def discord_unlink(request):
    """Remove the linked Discord account from the user's profile."""
    with get_db_session() as db:
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if not user or not user.discord_id:
            messages.error(request, "No Discord account is linked.")
            return redirect('questlog_web_profile')

        user.discord_id       = None
        user.discord_username = None
        user.discord_access_token_enc = None
        user.discord_refresh_token_enc = None
        user.discord_token_expires_at = None
        user.discord_email_verified = None
        user.discord_account_created_at = None
        user.discord_protection_status = None
        user.discord_protection_reasons = None
        user.discord_protection_checked_at = None
        user.discord_appeal_message = None
        user.discord_appealed_at = None
        user.updated_at       = int(time.time())
        db.commit()
        _remove_community_memberships(db, request.web_user.id, 'discord')

    messages.success(request, "Discord account disconnected.")
    return redirect('questlog_web_profile')


# --- Fluxer OAuth (account linking) -----------------------------------------

@web_login_required
@ratelimit(key='ip', rate='10/h', block=True)
def fluxer_link(request):
    """Start Fluxer OAuth2 to link a Fluxer account to the current QuestLog user."""
    if not _FLUXER_CLIENT_ID or not _FLUXER_REDIRECT_URI_QL:
        messages.error(request, "Fluxer linking is not configured on this server.")
        return redirect('questlog_web_profile')

    state = secrets.token_urlsafe(32)
    request.session['ql_fluxer_link_state'] = state
    request.session['ql_fluxer_link_ts']    = int(time.time())

    from urllib.parse import urlencode
    params = {
        'client_id':     _FLUXER_CLIENT_ID,
        'redirect_uri':  _FLUXER_REDIRECT_URI_QL,
        'response_type': 'code',
        'scope':         'identify',
        'state':         state,
    }
    return redirect(f"{_FLUXER_AUTH_URL}?{urlencode(params)}")


@web_login_required
@ratelimit(key='ip', rate='10/h', block=True)
def fluxer_link_callback(request):
    logger.debug(f"fluxer_link_callback: hit by user={getattr(request, 'web_user', None) and request.web_user.id} GET_params={dict(request.GET)}")
    error = request.GET.get('error')
    if error:
        logger.warning(f"fluxer_link_callback: Fluxer returned error={error} for user={getattr(request, 'web_user', None) and request.web_user.id}")
        messages.error(request, f"Fluxer authorisation failed: {error}")
        return redirect('questlog_web_profile')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')

    stored_state = request.session.pop('ql_fluxer_link_state', None)
    stored_ts    = request.session.pop('ql_fluxer_link_ts', 0)

    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        logger.warning(f"fluxer_link_callback: invalid OAuth state - state={repr(state)} stored={repr(stored_state)} user={getattr(request, 'web_user', None) and request.web_user.id} GET_params={dict(request.GET)}")
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_profile')

    if int(time.time()) - stored_ts > 600:
        logger.warning(f"fluxer_link_callback: OAuth session expired for user={request.web_user.id}")
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_profile')

    if not code:
        logger.warning(f"fluxer_link_callback: no code received for user={request.web_user.id}")
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_profile')

    # Exchange code for access token (multipart/form-data per Fluxer spec)
    try:
        token_resp = _requests.post(_FLUXER_TOKEN_URL, data={
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  _FLUXER_REDIRECT_URI_QL,
            'client_id':     _FLUXER_CLIENT_ID,
            'client_secret': _FLUXER_CLIENT_SECRET,
        }, timeout=10)
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token   = token_data.get('access_token')
        refresh_token  = token_data.get('refresh_token')
        expires_in     = int(token_data.get('expires_in', 0) or 0)
        token_expires_at = int(time.time()) + expires_in if expires_in else None
    except Exception as e:
        logger.error(f"fluxer_link_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Fluxer. Please try again.")
        return redirect('questlog_web_profile')

    # Get user info
    try:
        user_resp = _requests.get(
            _FLUXER_USERINFO_URL,
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10,
        )
        user_resp.raise_for_status()
        fluxer_data = user_resp.json()
    except Exception as e:
        logger.error(f"fluxer_link_callback: user info fetch failed: {e}")
        messages.error(request, "Failed to retrieve Fluxer profile. Please try again.")
        return redirect('questlog_web_profile')

    fluxer_id       = str(fluxer_data.get('id', ''))
    fluxer_username = fluxer_data.get('global_name') or fluxer_data.get('username', '')

    if not fluxer_id:
        messages.error(request, "Could not read Fluxer ID. Please try again.")
        return redirect('questlog_web_profile')

    with get_db_session() as db:
        # One Fluxer account per QuestLog account
        existing = db.query(WebUser).filter(
            WebUser.fluxer_id == fluxer_id,
            WebUser.id != request.web_user.id,
        ).first()
        if existing:
            messages.error(request, "That Fluxer account is already linked to another QuestLog account.")
            return redirect('questlog_web_profile')

        from app.utils.encryption import encrypt_token as _enc
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        user.fluxer_id       = fluxer_id
        user.fluxer_username = fluxer_username
        user.updated_at      = int(time.time())
        # Store tokens encrypted so custom-status sync can use them without re-auth
        if access_token:
            user.fluxer_access_token_enc  = _enc(access_token)
        if refresh_token:
            user.fluxer_refresh_token_enc = _enc(refresh_token)
        user.fluxer_token_expires_at = token_expires_at
        db.commit()
        web_user_id = user.id
        already_migrated = bool(user.fluxer_xp_migrated)

    # One-time migration: transfer accumulated bot XP to the site profile in a single transaction
    if not already_migrated:
        try:
            with get_db_session() as db2:
                xp_row = db2.execute(sa_text(
                    "SELECT COALESCE(SUM(xp), 0) AS total_xp FROM fluxer_member_xp WHERE user_id = :uid"
                ), {"uid": int(fluxer_id)}).fetchone()
                accumulated_xp = int(xp_row.total_xp) if xp_row else 0
                # Use MAX(accumulated, current web_xp) to avoid double-counting dual-write
                user2_xp_check = db2.execute(sa_text(
                    "SELECT web_xp FROM web_users WHERE id=:uid"
                ), {"uid": web_user_id}).scalar() or 0
                migration_xp = max(accumulated_xp, user2_xp_check) - user2_xp_check

                if migration_xp > 0:
                    now = int(time.time())
                    user2 = db2.query(WebUser).filter_by(id=web_user_id).with_for_update().first()
                    if user2:
                        old_xp = user2.web_xp or 0
                        new_xp = old_xp + migration_xp

                        db2.add(WebXpEvent(
                            user_id=web_user_id,
                            action_type='fluxer_migration',
                            xp=migration_xp,
                            source='fluxer',
                            ref_id=f'migrate_{fluxer_id}',
                            created_at=now,
                        ))
                        user2.web_xp = new_xp

                        # Award HP for every 50-XP threshold crossed
                        thresholds_crossed = (new_xp // XP_TO_HP_THRESHOLD) - (old_xp // XP_TO_HP_THRESHOLD)
                        if thresholds_crossed > 0:
                            hp_from_xp = thresholds_crossed * HP_PER_THRESHOLD
                            user2.hero_points = (user2.hero_points or 0) + hp_from_xp
                            db2.add(WebHeroPointEvent(
                                user_id=web_user_id, action_type='xp_conversion',
                                points=hp_from_xp, source='fluxer',
                                ref_id=f'xp_{new_xp}', created_at=now,
                            ))

                        # Level-up check
                        old_level = user2.web_level or 1
                        new_level = _get_level_for_xp(new_xp, db2)
                        if new_level > old_level:
                            user2.web_level = new_level
                            hp_from_level = (new_level - old_level) * HP_PER_LEVEL
                            user2.hero_points = (user2.hero_points or 0) + hp_from_level
                            db2.add(WebHeroPointEvent(
                                user_id=web_user_id, action_type='level_up',
                                points=hp_from_level, source='fluxer',
                                ref_id=f'level_{new_level}', created_at=now,
                            ))

                # Always mark migrated (even if 0 XP, so we never retry)
                db2.execute(sa_text(
                    "UPDATE web_users SET fluxer_xp_migrated = 1 WHERE id = :uid"
                ), {"uid": web_user_id})
                db2.commit()
        except Exception as e:
            logger.error(f"Fluxer XP migration failed for user {web_user_id}: {e}")

    # Sync community memberships from Fluxer guilds
    try:
        with get_db_session() as db_sync:
            _sync_community_memberships(db_sync, web_user_id, 'fluxer', fluxer_id)
    except Exception as e:
        logger.error(f"fluxer_link: community sync failed for user {web_user_id}: {e}")

    messages.success(request, f"Fluxer account @{fluxer_username} linked successfully!")
    return redirect('questlog_web_profile')


@require_http_methods(["POST"])
@web_login_required
def fluxer_unlink(request):
    """Remove the linked Fluxer account from the user's profile."""
    with get_db_session() as db:
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if not user or not user.fluxer_id:
            messages.error(request, "No Fluxer account is linked.")
            return redirect('questlog_web_profile')

        user.fluxer_id                = None
        user.fluxer_username          = None
        user.fluxer_access_token_enc  = None
        user.fluxer_refresh_token_enc = None
        user.fluxer_token_expires_at  = None
        user.fluxer_sync_custom_status = False
        user.updated_at               = int(time.time())
        db.commit()
        _remove_community_memberships(db, request.web_user.id, 'fluxer')

    messages.success(request, "Fluxer account disconnected.")
    return redirect('questlog_web_profile')


# --- Fluxer dashboard login (no QL account required) -------------------------

@ratelimit(key='ip', rate='20/h', block=True)
def fluxer_dashboard_login(request):
    """Start Fluxer OAuth2 for dashboard access without requiring a QL account.
    Stores a lite session (fluxer_id + username only). Redirects to the guild
    dashboard after auth, or to the Fluxer guild list if no next param."""
    if not _FLUXER_CLIENT_ID:
        messages.error(request, "Fluxer login is not configured on this server.")
        return redirect('questlog_web_home')

    state = secrets.token_urlsafe(32)
    next_url = request.GET.get('next', '')
    request.session['fluxer_dash_state'] = state
    request.session['fluxer_dash_ts']    = int(time.time())
    request.session['fluxer_dash_next']  = next_url

    from urllib.parse import urlencode
    from django.conf import settings as _s
    redirect_uri = getattr(_s, 'FLUXER_REDIRECT_URI_DASHBOARD', _FLUXER_REDIRECT_URI_QL)
    params = {
        'client_id':     _FLUXER_CLIENT_ID,
        'redirect_uri':  redirect_uri,
        'response_type': 'code',
        'scope':         'identify',
        'state':         state,
    }
    return redirect(f"{_FLUXER_AUTH_URL}?{urlencode(params)}")


@ratelimit(key='ip', rate='20/h', block=True)
def fluxer_dashboard_callback(request):
    """Fluxer redirects here after dashboard login. Creates a lite session -
    no QL account needed. All OWASP checks preserved (state, timing, CSRF)."""
    error = request.GET.get('error')
    if error:
        messages.error(request, f"Fluxer login failed: {error}")
        return redirect('questlog_web_home')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')

    stored_state = request.session.pop('fluxer_dash_state', None)
    stored_ts    = request.session.pop('fluxer_dash_ts', 0)
    next_url     = request.session.pop('fluxer_dash_next', '')

    # OWASP: validate state token to prevent CSRF
    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        messages.error(request, "Invalid login state. Please try again.")
        return redirect('questlog_web_home')

    # OWASP: expire OAuth sessions after 10 minutes
    if int(time.time()) - stored_ts > 600:
        messages.error(request, "Login session expired. Please try again.")
        return redirect('questlog_web_home')

    if not code:
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_home')

    from django.conf import settings as _s
    redirect_uri = getattr(_s, 'FLUXER_REDIRECT_URI_DASHBOARD', _FLUXER_REDIRECT_URI_QL)

    try:
        token_resp = _requests.post(_FLUXER_TOKEN_URL, data={
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  redirect_uri,
            'client_id':     _FLUXER_CLIENT_ID,
            'client_secret': _FLUXER_CLIENT_SECRET,
        }, timeout=10)
        token_resp.raise_for_status()
        access_token = token_resp.json().get('access_token')
    except Exception as e:
        logger.error(f"fluxer_dashboard_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Fluxer. Please try again.")
        return redirect('questlog_web_home')

    try:
        user_resp = _requests.get(
            _FLUXER_USERINFO_URL,
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10,
        )
        user_resp.raise_for_status()
        fluxer_data = user_resp.json()
    except Exception as e:
        logger.error(f"fluxer_dashboard_callback: user info fetch failed: {e}")
        messages.error(request, "Failed to retrieve Fluxer profile. Please try again.")
        return redirect('questlog_web_home')

    fluxer_id       = str(fluxer_data.get('id', ''))
    fluxer_username = fluxer_data.get('global_name') or fluxer_data.get('username', '')

    if not fluxer_id:
        messages.error(request, "Could not read Fluxer ID. Please try again.")
        return redirect('questlog_web_home')

    with get_db_session() as db:
        linked_user = db.query(WebUser).filter_by(fluxer_id=fluxer_id).first()
        if _web_user_restricted(linked_user):
            return _restricted_sso_response(request)
        fluxer_email = fluxer_data.get('email', '')
        if (
            fluxer_email
            and _fluxer_email_verified(fluxer_data)
            and _find_restricted_web_user_by_verified_email(db, fluxer_email)
        ):
            return _restricted_sso_response(request)

    # Rotate session ID before writing auth data (session fixation prevention)
    request.session.cycle_key()

    # Store lite session - no QL account created or required
    request.session['fluxer_session_id']       = fluxer_id
    request.session['fluxer_session_username'] = fluxer_username
    request.session['fluxer_session_ts']       = int(time.time())

    from .helpers import safe_redirect_url
    safe_next = safe_redirect_url(next_url, default='dashboard/fluxer/')
    return redirect(safe_next)


# --- Discord dashboard login (no QL account required) ------------------------

@ratelimit(key='ip', rate='20/h', block=True)
def discord_dashboard_login(request):
    """Start Discord OAuth2 for dashboard access without requiring a QL account."""
    if not _DISCORD_CLIENT_ID:
        messages.error(request, "Discord login is not configured on this server.")
        return redirect('questlog_web_home')

    state = secrets.token_urlsafe(32)
    next_url = request.GET.get('next', '')
    request.session['discord_dash_state'] = state
    request.session['discord_dash_ts']    = int(time.time())
    request.session['discord_dash_next']  = next_url

    from urllib.parse import urlencode
    from django.conf import settings as _s
    redirect_uri = getattr(_s, 'DISCORD_REDIRECT_URI_DASHBOARD', _DISCORD_REDIRECT_URI_QL)
    params = {
        'client_id':     _DISCORD_CLIENT_ID,
        'redirect_uri':  redirect_uri,
        'response_type': 'code',
        'scope':         'identify email',
        'state':         state,
    }
    return redirect(f"{_DISCORD_AUTH_URL}?{urlencode(params)}")


@ratelimit(key='ip', rate='20/h', block=True)
def discord_dashboard_callback(request):
    """Discord redirects here after dashboard login. Creates a lite session -
    no QL account needed. All OWASP checks preserved."""
    error = request.GET.get('error')
    if error:
        messages.error(request, f"Discord login failed: {error}")
        return redirect('questlog_web_home')

    code  = request.GET.get('code',  '')
    state = request.GET.get('state', '')

    stored_state = request.session.pop('discord_dash_state', None)
    stored_ts    = request.session.pop('discord_dash_ts', 0)
    next_url     = request.session.pop('discord_dash_next', '')

    if not state or not stored_state or not hmac.compare_digest(state, stored_state):
        messages.error(request, "Invalid login state. Please try again.")
        return redirect('questlog_web_home')

    if int(time.time()) - stored_ts > 600:
        messages.error(request, "Login session expired. Please try again.")
        return redirect('questlog_web_home')

    if not code:
        messages.error(request, "No authorisation code received.")
        return redirect('questlog_web_home')

    from django.conf import settings as _s
    redirect_uri = getattr(_s, 'DISCORD_REDIRECT_URI_DASHBOARD', _DISCORD_REDIRECT_URI_QL)

    try:
        token_resp = _requests.post(_DISCORD_TOKEN_URL, data={
            'grant_type':    'authorization_code',
            'code':          code,
            'redirect_uri':  redirect_uri,
            'client_id':     _DISCORD_CLIENT_ID,
            'client_secret': _DISCORD_CLIENT_SECRET,
        }, timeout=10)
        token_resp.raise_for_status()
        access_token = token_resp.json().get('access_token')
    except Exception as e:
        logger.error(f"discord_dashboard_callback: token exchange failed: {e}")
        messages.error(request, "Failed to connect to Discord. Please try again.")
        return redirect('questlog_web_home')

    try:
        user_resp = _requests.get(
            'https://discord.com/api/users/@me',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10,
        )
        user_resp.raise_for_status()
        discord_data = user_resp.json()
    except Exception as e:
        logger.error(f"discord_dashboard_callback: user info fetch failed: {e}")
        messages.error(request, "Failed to retrieve Discord profile. Please try again.")
        return redirect('questlog_web_home')

    discord_id       = str(discord_data.get('id', ''))
    discord_username = discord_data.get('global_name') or discord_data.get('username', '')

    if not discord_id:
        messages.error(request, "Could not read Discord ID. Please try again.")
        return redirect('questlog_web_home')

    with get_db_session() as db:
        known_member = db.query(WebUser).filter_by(discord_id=discord_id).first()
        if _web_user_restricted(known_member):
            return _restricted_sso_response(request)
        discord_email = discord_data.get('email', '')
        if (
            discord_email
            and discord_data.get('verified') is True
            and _find_restricted_web_user_by_verified_email(db, discord_email)
        ):
            return _restricted_sso_response(request)
        assessment = None if known_member else assess_discord_identity(
            discord_data,
            moderation_reasons=moderation_reasons_for(db, discord_id),
        )
    if assessment is not None and not assessment.approved:
        request.session['discord_protection_denial'] = {
            'discord_id': discord_id,
            'reasons': list(assessment.reasons),
            'checked_at': assessment.checked_at,
        }
        messages.error(request, "This Discord account does not meet the dashboard account protection requirements.")
        return redirect('questlog_web_discord_protection')

    # Rotate session ID before writing auth data (session fixation prevention)
    request.session.cycle_key()

    # Store lite session - no QL account created or required
    request.session['discord_session_id']       = discord_id
    request.session['discord_session_username'] = discord_username
    request.session['discord_session_ts']       = int(time.time())

    from .helpers import safe_redirect_url
    safe_next = safe_redirect_url(next_url, default='dashboard/discord/')
    return redirect(safe_next)


@require_http_methods(["GET", "POST"])
def discord_protection(request):
    """Explain a Discord restriction and accept one pending appeal per account."""
    web_user = get_web_user(request)
    denial = request.session.get('discord_protection_denial') or {}

    if request.method == 'POST':
        if not web_user or not is_discord_restricted(web_user):
            messages.error(request, "Sign in to the restricted QuestLog account before appealing.")
            return redirect('questlog_web_discord_protection')
        appeal_message = re.sub(
            r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+',
            '',
            request.POST.get('appeal_message', ''),
        ).strip()[:1000]
        if len(appeal_message) < 20:
            messages.error(request, "Please include at least 20 characters so the team can review the appeal.")
            return redirect('questlog_web_discord_protection')
        with get_db_session() as db:
            user = db.query(WebUser).filter_by(id=web_user.id).first()
            if not user or not is_discord_restricted(user):
                messages.error(request, "This account is no longer restricted.")
                return redirect('questlog_web_home')
            user.discord_protection_status = STATUS_APPEAL_PENDING
            user.discord_appeal_message = appeal_message
            user.discord_appealed_at = int(time.time())
            user.updated_at = int(time.time())
            db.commit()
            notice_username = user.username
            notice_user_id = user.id
            notice_email_verified = bool(user.email_verified)
            notice_reasons = protection_reason_codes(user)
        _log_new_member(
            username=notice_username,
            profile_url=(
                f'https://questlog.casual-heroes.com/u/{notice_username}/'
            ),
            event='discord_review_requested',
            method='Discord protection appeal',
            user_id=notice_user_id,
            email_verified=notice_email_verified,
            remote_ip=_get_remote_ip(request),
            protection_status=STATUS_APPEAL_PENDING,
            risk_reasons=notice_reasons,
        )
        messages.success(request, "Your appeal was submitted. Access stays restricted until an administrator reviews it.")
        return redirect('questlog_web_discord_protection')

    if web_user:
        reasons = protection_reason_messages(web_user)
        status = web_user.discord_protection_status
        appealed_at = web_user.discord_appealed_at
    else:
        reasons = [
            REASON_MESSAGES.get(reason, reason)
            for reason in denial.get('reasons', [])
            if isinstance(reason, str)
        ]
        status = 'denied'
        appealed_at = None

    return render(request, 'questlog_web/discord_protection.html', {
        'web_user': web_user,
        'protection_reasons': reasons,
        'protection_status': status,
        'appealed_at': appealed_at,
        'minimum_age_days': getattr(django_settings, 'DISCORD_MIN_ACCOUNT_AGE_DAYS', 60),
    }, status=403 if reasons else 200)


# --- Twitch OAuth (creator profile) -----------------------------------------

@web_login_required
def twitch_oauth_initiate(request):
    """Start Twitch OAuth to link Twitch account to creator profile."""
    state = secrets.token_urlsafe(32)
    request.session['twitch_oauth_state'] = state
    request.session['twitch_oauth_ts'] = int(time.time())

    redirect_uri = django_settings.TWITCH_REDIRECT_URI_QL
    client_id = django_settings.TWITCH_CLIENT_ID
    if not client_id:
        messages.error(request, "Twitch integration is not configured.")
        return redirect('questlog_web_creator_studio')

    scopes = (
        'user:read:email channel:read:subscriptions '
        'user:read:chat user:bot channel:bot channel:manage:clips'
    )
    auth_url = (
        f"https://id.twitch.tv/oauth2/authorize?"
        f"client_id={client_id}&redirect_uri={redirect_uri}"
        f"&response_type=code&scope={scopes}&state={state}&force_verify=true"
    )
    return redirect(auth_url)


@web_login_required
def twitch_oauth_callback(request):
    """Handle Twitch OAuth callback - store encrypted tokens on creator profile."""
    from app.utils.encryption import encrypt_token

    code = request.GET.get('code')
    state = request.GET.get('state')
    error = request.GET.get('error')

    if error or not code:
        messages.error(request, "Twitch authorization was cancelled or failed.")
        return redirect('questlog_web_creator_studio')

    saved_state = request.session.pop('twitch_oauth_state', None)
    saved_ts = request.session.pop('twitch_oauth_ts', None)
    if not saved_state or not state or not hmac.compare_digest(state, saved_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_creator_studio')
    if saved_ts and (int(time.time()) - saved_ts) > 1800:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_creator_studio')

    try:
        from app.services.twitch_service import TwitchService
        svc = TwitchService()
        redirect_uri = django_settings.TWITCH_REDIRECT_URI_QL
        token_data = _requests.post(
            'https://id.twitch.tv/oauth2/token',
            data={
                'client_id': svc.client_id,
                'client_secret': svc.client_secret,
                'code': code,
                'grant_type': 'authorization_code',
                'redirect_uri': redirect_uri,
            },
            timeout=10,
        ).json()

        access_token = token_data.get('access_token')
        refresh_token = token_data.get('refresh_token')
        if not access_token:
            messages.error(request, "Failed to get Twitch access token.")
            return redirect('questlog_web_creator_studio')

        user_info = svc.get_user_info(access_token)
        channel_info = svc.get_channel_info(access_token, user_info['id'])
    except Exception as e:
        logger.error(f"Twitch OAuth callback error: {e}")
        messages.error(request, "Failed to connect Twitch account.")
        return redirect('questlog_web_creator_studio')

    now = int(time.time())
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile:
            profile = WebCreatorProfile(
                user_id=request.web_user.id,
                display_name=request.web_user.display_name or request.web_user.username,
                allow_discovery=False,  # User must explicitly opt in on the creator form
                created_at=now,
                updated_at=now,
            )
            db.add(profile)

        profile.twitch_user_id = user_info['id']
        profile.twitch_display_name = user_info['display_name']
        profile.twitch_avatar_url = user_info.get('profile_image_url') or None
        profile.twitch_access_token = encrypt_token(access_token)
        profile.twitch_refresh_token = encrypt_token(refresh_token) if refresh_token else None
        profile.twitch_token_expires = now + token_data.get('expires_in', 3600)
        profile.twitch_follower_count = channel_info.get('follower_count', 0)
        profile.twitch_url = f"https://twitch.tv/{user_info['login']}"
        profile.twitch_last_synced = now
        # Auto-populate avatar from Twitch if not already set
        if not profile.avatar_url and user_info.get('profile_image_url'):
            profile.avatar_url = user_info['profile_image_url']
        profile.updated_at = now
        db.commit()

    request.session.cycle_key()
    messages.success(request, f"Twitch account connected: {user_info['display_name']}")
    return redirect('questlog_web_creator_studio')


@require_http_methods(["POST"])
@web_login_required
def twitch_disconnect(request):
    """Disconnect Twitch from creator profile, revoke tokens."""
    from app.utils.encryption import decrypt_token

    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile or not profile.twitch_user_id:
            messages.error(request, "No Twitch account connected.")
            return redirect('questlog_web_creator_studio')

        if profile.twitch_access_token:
            try:
                token = decrypt_token(profile.twitch_access_token)
                _requests.post(
                    'https://id.twitch.tv/oauth2/revoke',
                    data={'client_id': django_settings.TWITCH_CLIENT_ID, 'token': token},
                    timeout=10,
                )
            except Exception:
                pass  # Best-effort revocation

        profile.twitch_user_id = None
        profile.twitch_display_name = None
        profile.twitch_avatar_url = None
        profile.twitch_access_token = None
        profile.twitch_refresh_token = None
        profile.twitch_token_expires = None
        profile.twitch_follower_count = 0
        profile.twitch_url = None
        profile.twitch_last_synced = None
        profile.updated_at = int(time.time())
        db.commit()

    messages.success(request, "Twitch account disconnected.")
    return redirect('questlog_web_creator_studio')


# --- YouTube OAuth (creator profile) ----------------------------------------

@web_login_required
def youtube_oauth_initiate(request):
    """Start YouTube OAuth to link YouTube account to creator profile."""
    state = secrets.token_urlsafe(32)
    request.session['youtube_oauth_state'] = state
    request.session['youtube_oauth_ts'] = int(time.time())

    client_id = django_settings.YOUTUBE_CLIENT_ID
    redirect_uri = django_settings.YOUTUBE_REDIRECT_URI_QL
    if not client_id:
        messages.error(request, "YouTube integration is not configured.")
        return redirect('questlog_web_creator_studio')

    scopes = ' '.join(django_settings.YOUTUBE_OAUTH_SCOPES)
    from urllib.parse import urlencode
    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth?"
        + urlencode({
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': scopes,
            'access_type': 'offline',
            'prompt': 'consent',
            'state': state,
        })
    )
    return redirect(auth_url)


@web_login_required
def youtube_oauth_callback(request):
    """Handle YouTube OAuth callback - store encrypted tokens on creator profile."""
    from app.utils.encryption import encrypt_token

    code = request.GET.get('code')
    state = request.GET.get('state')
    error = request.GET.get('error')

    if error or not code:
        messages.error(request, "YouTube authorization was cancelled or failed.")
        return redirect('questlog_web_creator_studio')

    saved_state = request.session.pop('youtube_oauth_state', None)
    saved_ts = request.session.pop('youtube_oauth_ts', None)
    if not saved_state or not state or not hmac.compare_digest(state, saved_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_creator_studio')
    if saved_ts and (int(time.time()) - saved_ts) > 1800:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_creator_studio')

    try:
        redirect_uri = django_settings.YOUTUBE_REDIRECT_URI_QL
        token_resp = _requests.post(
            'https://oauth2.googleapis.com/token',
            data={
                'code': code,
                'client_id': django_settings.YOUTUBE_CLIENT_ID,
                'client_secret': django_settings.YOUTUBE_CLIENT_SECRET,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code',
            },
            timeout=10,
        )
        token_data = token_resp.json()

        access_token = token_data.get('access_token')
        refresh_token = token_data.get('refresh_token')
        if not access_token:
            logger.error(
                "YouTube token exchange failed: HTTP %s error=%s",
                token_resp.status_code,
                str(token_data.get('error') or 'missing_access_token')[:100],
            )
            messages.error(request, "Failed to get YouTube access token.")
            return redirect('questlog_web_creator_studio')

        from app.services.youtube_service import YouTubeService
        svc = YouTubeService()
        channel_info = svc.get_channel_info(access_token)
    except Exception as e:
        logger.error(f"YouTube OAuth callback error: {e}")
        messages.error(request, "Failed to connect YouTube account.")
        return redirect('questlog_web_creator_studio')

    now = int(time.time())
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile:
            profile = WebCreatorProfile(
                user_id=request.web_user.id,
                display_name=request.web_user.display_name or request.web_user.username,
                allow_discovery=False,  # User must explicitly opt in on the creator form
                created_at=now,
                updated_at=now,
            )
            db.add(profile)

        custom_url = channel_info.get('custom_url', '')
        profile.youtube_channel_id = channel_info['id']
        profile.youtube_channel_name = channel_info.get('title', '')
        profile.youtube_avatar_url = channel_info.get('thumbnail_url') or None
        profile.youtube_access_token = encrypt_token(access_token)
        profile.youtube_refresh_token = encrypt_token(refresh_token) if refresh_token else None
        profile.youtube_token_expires = now + token_data.get('expires_in', 3600)
        profile.youtube_subscriber_count = channel_info.get('subscriber_count', 0)
        profile.youtube_video_count = channel_info.get('video_count', 0)
        if custom_url:
            profile.youtube_url = f"https://youtube.com/{custom_url}"
        elif channel_info.get('id'):
            profile.youtube_url = f"https://youtube.com/channel/{channel_info['id']}"
        profile.youtube_last_synced = now
        # Auto-populate banner from YouTube if not already set
        if not profile.banner_url and channel_info.get('banner_url'):
            profile.banner_url = channel_info['banner_url']
        # Auto-populate avatar from YouTube thumbnail if not already set
        if not profile.avatar_url and channel_info.get('thumbnail_url'):
            profile.avatar_url = channel_info['thumbnail_url']
        profile.updated_at = now

        # Sync channel ID to WebUser so check_live_status cron can find this user
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if user:
            user.youtube_channel_id = channel_info['id']

        db.commit()

    messages.success(request, f"YouTube channel connected: {channel_info.get('title', 'Unknown')}")
    return redirect('questlog_web_creator_studio')


@require_http_methods(["POST"])
@web_login_required
def youtube_disconnect(request):
    """Disconnect YouTube from creator profile."""
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile or not profile.youtube_channel_id:
            messages.error(request, "No YouTube account connected.")
            return redirect('questlog_web_creator_studio')

        profile.youtube_channel_id = None
        profile.youtube_channel_name = None
        profile.youtube_avatar_url = None
        profile.youtube_access_token = None
        profile.youtube_refresh_token = None
        profile.youtube_token_expires = None
        profile.youtube_subscriber_count = 0
        profile.youtube_video_count = 0
        profile.youtube_url = None
        profile.youtube_last_synced = None
        profile.updated_at = int(time.time())

        # Clear from WebUser too
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if user:
            user.youtube_channel_id = None
            user.youtube_channel_name = None
        db.commit()

    messages.success(request, "YouTube account disconnected.")
    return redirect('questlog_web_creator_studio')


# --- Kick OAuth (creator profile) --------------------------------------------

@web_login_required
def kick_oauth_initiate(request):
    """Start Kick OAuth to link Kick account to creator profile."""
    state = secrets.token_urlsafe(32)
    request.session['kick_oauth_state'] = state
    request.session['kick_oauth_ts'] = int(time.time())

    client_id = getattr(django_settings, 'KICK_CLIENT_ID', '')
    redirect_uri = getattr(django_settings, 'KICK_REDIRECT_URI_QL', '')
    if not client_id:
        messages.error(request, "Kick integration is not configured.")
        return redirect('questlog_web_creator_studio')

    from urllib.parse import urlencode
    auth_url = (
        "https://id.kick.com/oauth/authorize?"
        + urlencode({
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': 'user:read channel:read',
            'state': state,
        })
    )
    return redirect(auth_url)


@web_login_required
def kick_oauth_callback(request):
    """Handle Kick OAuth callback - store encrypted tokens on creator profile."""
    from app.utils.encryption import encrypt_token

    code = request.GET.get('code')
    state = request.GET.get('state')
    error = request.GET.get('error')

    if error or not code:
        messages.error(request, "Kick authorization was cancelled or failed.")
        return redirect('questlog_web_creator_studio')

    saved_state = request.session.pop('kick_oauth_state', None)
    saved_ts = request.session.pop('kick_oauth_ts', None)
    if not saved_state or not state or not hmac.compare_digest(state, saved_state):
        messages.error(request, "Invalid OAuth state. Please try again.")
        return redirect('questlog_web_creator_studio')
    if saved_ts and (int(time.time()) - saved_ts) > 1800:
        messages.error(request, "OAuth session expired. Please try again.")
        return redirect('questlog_web_creator_studio')

    client_id = getattr(django_settings, 'KICK_CLIENT_ID', '')
    client_secret = getattr(django_settings, 'KICK_CLIENT_SECRET', '')
    redirect_uri = getattr(django_settings, 'KICK_REDIRECT_URI_QL', '')

    try:
        token_resp = _requests.post(
            'https://id.kick.com/oauth/token',
            data={
                'code': code,
                'client_id': client_id,
                'client_secret': client_secret,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code',
            },
            timeout=10,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()

        access_token = token_data.get('access_token')
        refresh_token = token_data.get('refresh_token')
        if not access_token:
            messages.error(request, "Failed to get Kick access token.")
            return redirect('questlog_web_creator_studio')

        # Fetch user info
        user_resp = _requests.get(
            'https://api.kick.com/public/v1/users',
            headers={'Authorization': f'Bearer {access_token}', 'Client-Id': client_id},
            timeout=10,
        )
        user_resp.raise_for_status()
        user_data = user_resp.json().get('data', [{}])[0]
        kick_user_id = str(user_data.get('user_id', '') or user_data.get('id', ''))
        kick_username = user_data.get('username', '') or user_data.get('name', '')
        kick_display_name = user_data.get('name', '') or kick_username

        # Fetch channel info to get slug
        channel_resp = _requests.get(
            'https://api.kick.com/public/v1/channels',
            params={'broadcaster_user_id': kick_user_id} if kick_user_id else {},
            headers={'Authorization': f'Bearer {access_token}', 'Client-Id': client_id},
            timeout=10,
        )
        kick_slug = kick_username  # fallback to username as slug
        kick_follower_count = 0
        if channel_resp.ok:
            ch_data = channel_resp.json().get('data', [{}])
            if ch_data:
                kick_slug = ch_data[0].get('slug', kick_username) or kick_username
                kick_follower_count = ch_data[0].get('followers_count', 0) or 0

    except Exception as e:
        logger.error(f"Kick OAuth callback error: {e}")
        messages.error(request, "Failed to connect Kick account.")
        return redirect('questlog_web_creator_studio')

    now = int(time.time())
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile:
            profile = WebCreatorProfile(
                user_id=request.web_user.id,
                display_name=request.web_user.display_name or request.web_user.username,
                allow_discovery=False,
                created_at=now,
                updated_at=now,
            )
            db.add(profile)

        profile.kick_user_id = kick_user_id
        profile.kick_display_name = kick_display_name
        profile.kick_access_token = encrypt_token(access_token)
        profile.kick_refresh_token = encrypt_token(refresh_token) if refresh_token else None
        profile.kick_token_expires = now + token_data.get('expires_in', 3600)
        profile.kick_slug = kick_slug
        profile.kick_follower_count = kick_follower_count
        profile.kick_url = f"https://kick.com/{kick_slug}"
        profile.kick_last_synced = now
        profile.updated_at = now
        db.commit()

    messages.success(request, f"Kick account connected: {kick_display_name or kick_slug}")
    return redirect('questlog_web_creator_studio')


@require_http_methods(["POST"])
@web_login_required
def kick_disconnect(request):
    """Disconnect Kick from creator profile."""
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if not profile or not profile.kick_user_id:
            messages.error(request, "No Kick account connected.")
            return redirect('questlog_web_creator_studio')

        profile.kick_user_id = None
        profile.kick_display_name = None
        profile.kick_access_token = None
        profile.kick_refresh_token = None
        profile.kick_token_expires = None
        profile.kick_slug = None
        profile.kick_follower_count = 0
        profile.kick_url = None
        profile.kick_last_synced = None
        profile.updated_at = int(time.time())
        db.commit()

    messages.success(request, "Kick account disconnected.")
    return redirect('questlog_web_creator_studio')


# =============================================================================
# PASSWORD RESET
# =============================================================================

def _revoke_account_sessions(
    *, django_user_id=None, web_user_id=None, discord_id=None, fluxer_id=None,
    current_session=None,
):
    """Delete every live Django session bound to this QuestLog account."""
    django_id = str(django_user_id) if django_user_id is not None else None
    web_id = str(web_user_id) if web_user_id is not None else None
    discord_id = str(discord_id) if discord_id else None
    fluxer_id = str(fluxer_id) if fluxer_id else None
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        try:
            payload = session.get_decoded()
        except Exception:
            continue
        embedded_discord = payload.get('discord_user')
        embedded_discord_id = (
            str(embedded_discord.get('id'))
            if isinstance(embedded_discord, dict) and embedded_discord.get('id')
            else None
        )
        if (
            (django_id is not None and str(payload.get('_auth_user_id', '')) == django_id)
            or (web_id is not None and str(payload.get('web_user_id', '')) == web_id)
            or (web_id is not None and str(payload.get('web_2fa_pending_user_id', '')) == web_id)
            or (discord_id is not None and str(payload.get('discord_session_id', '')) == discord_id)
            or (discord_id is not None and embedded_discord_id == discord_id)
            or (fluxer_id is not None and str(payload.get('fluxer_session_id', '')) == fluxer_id)
        ):
            session.delete()
    if current_session is not None:
        # The current request may be one of the deleted rows. Flush its in-memory
        # session too so SessionMiddleware does not try to update that missing row.
        current_session.flush()

@ratelimit(key='ip', rate='5/h', block=True)
@require_http_methods(["GET", "POST"])
def password_reset_request(request):
    """Step 1: User enters their email to request a reset link."""
    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        # Always show success to avoid email enumeration
        if email:
            try:
                django_user = DjangoUser.objects.filter(email__iexact=email, is_active=True).first()
                if django_user:
                    with get_db_session() as db:
                        web_user = db.query(WebUser).filter_by(
                            username=django_user.username,
                        ).first()
                        if _web_user_restricted(web_user):
                            django_user = None
                if django_user:
                    # Include last 8 chars of password hash so token is invalidated after use
                    token = signing.dumps({
                        'uid': django_user.pk,
                        'ph': (django_user.password or '')[-8:],
                    }, salt=RESET_SALT)
                    reset_url = request.build_absolute_uri(f'password-reset/confirm/{token}/')
                    send_mail(
                        subject='Reset your QuestLog password',
                        message=(
                            f"Hi {django_user.username},\n\n"
                            f"Someone requested a password reset for your QuestLog account.\n\n"
                            f"Click the link below to set a new password:\n\n"
                            f"{reset_url}\n\n"
                            f"This link expires in 1 hour.\n\n"
                            f"If you didn't request this, you can safely ignore this email.\n\n"
                            f"- The QuestLog team"
                        ),
                        from_email=django_settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[django_user.email],
                        fail_silently=True,
                    )
                    logger.info(f"Password reset email sent for {django_user.username}")
            except Exception as e:
                logger.error(f"Password reset request error: {e}")
        return render(request, 'questlog_web/password_reset_request.html', {'sent': True})

    return render(request, 'questlog_web/password_reset_request.html', {})


@ratelimit(key='ip', rate='10/h', block=True)
@require_http_methods(["GET", "POST"])
def password_reset_confirm(request, token):
    """Step 2: User clicks link, sets new password."""
    error = None
    try:
        data = signing.loads(token, salt=RESET_SALT, max_age=RESET_MAX_AGE)
        uid = data.get('uid')
        pw_hash_snippet = data.get('ph', '')
        django_user = DjangoUser.objects.get(pk=uid, is_active=True)
        with get_db_session() as db:
            web_user = db.query(WebUser).filter_by(
                username=django_user.username,
            ).first()
            if _web_user_restricted(web_user):
                request.session.flush()
                return render(
                    request,
                    'questlog_web/password_reset_confirm.html',
                    {'invalid': True},
                )
        # Invalidate token if password has already been changed since it was issued.
        # We store the last 8 chars of the password hash in the token - if they
        # no longer match, the token has been used or the password changed.
        # Special case: accounts with no password (ph='') are allowed to use the
        # reset link to set a password for the first time. Once they set one,
        # the hash changes and the token is automatically invalidated.
        current_pw_tail = (django_user.password or '')[-8:]
        if pw_hash_snippet != current_pw_tail:
            if not (pw_hash_snippet == '' and current_pw_tail == ''):
                return render(request, 'questlog_web/password_reset_confirm.html', {'invalid': True})
    except signing.SignatureExpired:
        return render(request, 'questlog_web/password_reset_confirm.html', {'expired': True})
    except Exception as e:
        logger.error(f"Password reset confirm error for token: {type(e).__name__}: {e}")
        return render(request, 'questlog_web/password_reset_confirm.html', {'invalid': True})

    if request.method == 'POST':
        password1 = request.POST.get('password1', '')
        password2 = request.POST.get('password2', '')
        if password1 != password2:
            error = "Passwords do not match."
        else:
            try:
                validate_password(password1, django_user)
            except ValidationError as e:
                error = " ".join(e.messages)

        if not error:
            django_user.set_password(password1)
            django_user.save()
            with get_db_session() as db:
                web_user = db.query(WebUser).filter_by(
                    username=django_user.username,
                ).first()
                web_user_id = web_user.id if web_user else None
            _revoke_account_sessions(
                django_user_id=django_user.pk,
                web_user_id=web_user_id,
                current_session=request.session,
            )
            logger.info(f"Password reset completed for {django_user.username}")
            return render(request, 'questlog_web/password_reset_confirm.html', {'success': True})

    return render(request, 'questlog_web/password_reset_confirm.html', {
        'token': token,
        'username': django_user.username,
        'error': error,
    })
