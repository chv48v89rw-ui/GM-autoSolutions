from datetime import timedelta

from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import (
    Car, CarView, ChatUsage, Dealership, DealershipReview, Enquiry, Favorite,
    Report, Review, SubscriptionRequest, UserProfile,
)

MAX_LOGIN_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
SESSION_SECONDS = 8 * 60 * 60


def owner_dashboard_data():
    """Site-wide totals, activity and recent events, using a fixed number of queries."""
    now = timezone.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    last_15m, last_24h = now - timedelta(minutes=15), now - timedelta(hours=24)
    last_7d, last_30d = now - timedelta(days=7), now - timedelta(days=30)

    buyer, dealer = Q(user_type='buyer'), Q(user_type='dealership')
    people = UserProfile.objects.aggregate(
        buyers=Count('id', filter=buyer),
        dealer_users=Count('id', filter=dealer),
        buyers_new_7d=Count('id', filter=buyer & Q(created_at__gte=last_7d)),
        buyers_new_30d=Count('id', filter=buyer & Q(created_at__gte=last_30d)),
        now_buyers=Count('id', filter=buyer & Q(last_seen__gte=last_15m)),
        now_dealers=Count('id', filter=dealer & Q(last_seen__gte=last_15m)),
        day_buyers=Count('id', filter=buyer & Q(last_seen__gte=last_24h)),
        day_dealers=Count('id', filter=dealer & Q(last_seen__gte=last_24h)),
        week_users=Count('id', filter=Q(last_seen__gte=last_7d)),
    )
    dealerships = Dealership.objects.aggregate(
        total=Count('id'),
        approved=Count('id', filter=Q(is_approved=True)),
        pending=Count('id', filter=Q(is_approved=False)),
        verified=Count('id', filter=Q(is_verified=True)),
        premium=Count('id', filter=Q(is_premium=True)),
        new_7d=Count('id', filter=Q(created_at__gte=last_7d)),
        new_30d=Count('id', filter=Q(created_at__gte=last_30d)),
    )
    cars = Car.objects.aggregate(
        total=Count('id'),
        live=Count('id', filter=Q(is_approved=True, is_sold=False)),
        sold=Count('id', filter=Q(is_sold=True)),
        awaiting_review=Count('id', filter=Q(submitted_for_review=True, is_approved=False)),
        new_7d=Count('id', filter=Q(created_at__gte=last_7d)),
        new_30d=Count('id', filter=Q(created_at__gte=last_30d)),
    )
    enquiries = Enquiry.objects.aggregate(
        total=Count('id'),
        new_7d=Count('id', filter=Q(created_at__gte=last_7d)),
        new_30d=Count('id', filter=Q(created_at__gte=last_30d)),
        unanswered=Count('id', filter=Q(responded_at__isnull=True)),
    )
    views = CarView.objects.aggregate(
        today=Count('id', filter=Q(viewed_at__gte=today)),
        week=Count('id', filter=Q(viewed_at__gte=last_7d)),
        month=Count('id', filter=Q(viewed_at__gte=last_30d)),
        visitors_now=Count('ip_address', distinct=True, filter=Q(viewed_at__gte=last_15m)),
        visitors_24h=Count('ip_address', distinct=True, filter=Q(viewed_at__gte=last_24h)),
        visitors_7d=Count('ip_address', distinct=True, filter=Q(viewed_at__gte=last_7d)),
    )
    chat = ChatUsage.objects.filter(date=timezone.localdate()).aggregate(messages=Sum('messages_used'))

    attention = {
        'dealerships': dealerships['pending'],
        'listings': cars['awaiting_review'],
        'reports': Report.objects.filter(status='pending').count(),
        'reviews': Review.objects.filter(is_approved=False).count()
        + DealershipReview.objects.filter(is_approved=False).count(),
        'subscriptions': SubscriptionRequest.objects.filter(status='pending').count(),
    }

    return {
        'generated_at': now,
        'people': people,
        'dealerships': dealerships,
        'cars': cars,
        'enquiries': enquiries,
        'views': views,
        'chat_messages_today': chat['messages'] or 0,
        'favorites': Favorite.objects.count(),
        'attention': attention,
        'attention_total': sum(attention.values()),
        'top_cars': list(
            Car.objects.select_related('dealership')
            .annotate(recent_views=Count('views', filter=Q(views__viewed_at__gte=last_7d)))
            .filter(recent_views__gt=0).order_by('-recent_views', 'pk')[:5]
        ),
        'recent_signups': list(UserProfile.objects.select_related('user').order_by('-created_at')[:8]),
        'recent_enquiries': list(Enquiry.objects.select_related('car').order_by('-created_at')[:8]),
        'recent_listings': list(Car.objects.select_related('dealership').order_by('-created_at')[:8]),
    }


def _locked_out(key):
    return cache.get(key, 0) >= MAX_LOGIN_FAILURES


def _record_failure(key):
    cache.add(key, 0, LOCKOUT_SECONDS)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, LOCKOUT_SECONDS)


@never_cache
def owner_login(request):
    """Login for the site owner; only active superusers can sign in here."""
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect('owner_dashboard')

    error = ''
    status = 200
    if request.method == 'POST':
        key = f"owner-login-failures:{request.META.get('REMOTE_ADDR', '')}"
        if _locked_out(key):
            error, status = 'Too many failed attempts. Try again in 15 minutes.', 429
        else:
            user = authenticate(request, username=request.POST.get('username', ''), password=request.POST.get('password', ''))
            if user is not None and user.is_active and user.is_superuser:
                cache.delete(key)
                login(request, user)
                request.session.set_expiry(SESSION_SECONDS)
                return redirect('owner_dashboard')
            _record_failure(key)
            error, status = 'Invalid credentials.', 401
    return render(request, 'owner/login.html', {'error': error}, status=status)


@never_cache
def owner_dashboard(request):
    # Anyone who is not the owner gets a 404 so the page's existence isn't revealed.
    if not (request.user.is_authenticated and request.user.is_superuser and request.user.is_active):
        raise Http404
    return render(request, 'owner/dashboard.html', owner_dashboard_data())


@require_POST
def owner_logout(request):
    logout(request)
    return redirect('owner_login')
