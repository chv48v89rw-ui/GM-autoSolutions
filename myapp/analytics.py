from datetime import timedelta

from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from .models import Car, CarView, DealershipClick, DealershipReview, Enquiry, Favorite


def dealership_analytics_data(dealership):
    """Summarize recorded activity for this dealership without per-vehicle queries."""
    since = timezone.now() - timedelta(days=30)
    cars = Car.objects.filter(dealership=dealership)
    available = Q(is_approved=True, is_sold=False)
    inventory = cars.aggregate(
        total=Count('id'),
        active=Count('id', filter=available),
        drafts=Count('id', filter=Q(is_sold=False, is_approved=False, submitted_for_review=False)),
        pending=Count('id', filter=Q(is_sold=False, is_approved=False, submitted_for_review=True)),
        sold=Count('id', filter=Q(is_sold=True)),
        active_value=Sum('price', filter=available),
        active_average=Avg('price', filter=available),
    )
    views = CarView.objects.filter(car__dealership=dealership)
    view_counts = views.aggregate(
        total=Count('id'),
        recent=Count('id', filter=Q(viewed_at__gte=since)),
    )
    enquiries = Enquiry.objects.filter(Q(dealership=dealership) | Q(car__dealership=dealership))
    enquiry_counts = enquiries.aggregate(
        total=Count('id'),
        recent=Count('id', filter=Q(created_at__gte=since)),
        unread=Count('id', filter=Q(is_read=False)),
        answered=Count('id', filter=Q(responded_at__isnull=False)),
    )
    reviews = DealershipReview.objects.filter(dealership=dealership, is_approved=True).aggregate(
        total=Count('id'), average=Avg('rating')
    )
    return {
        'dealership': dealership,
        'inventory': inventory,
        'views': view_counts,
        'enquiries': enquiry_counts,
        'reviews': reviews,
        'favorites': Favorite.objects.filter(car__dealership=dealership).count(),
        'click_total': DealershipClick.objects.filter(dealership=dealership).count(),
    }


def dealership_metric_data(dealership, metric_type):
    """Fetch only the bounded data needed by the selected detail page."""
    data = {'dealership': dealership}
    cars = Car.objects.filter(dealership=dealership)
    distributions = {
        'make-distribution': ('make', None, 'make_distribution'),
        'fuel-types': ('fuel_type', Car.FUEL_CHOICES, 'fuel_distribution'),
        'body-types': ('body_type', Car.BODY_TYPE_CHOICES, 'body_distribution'),
        'transmissions': ('transmission', Car.TRANSMISSION_CHOICES, 'transmission_distribution'),
        'conditions': ('condition', Car.CONDITION_CHOICES, 'condition_distribution'),
    }
    if metric_type in distributions:
        field, choices, context_key = distributions[metric_type]
        labels = dict(choices or [])
        rows = cars.order_by().values(field).annotate(total=Count('id')).order_by('-total', field)[:20]
        data[context_key] = [
            {'label': labels.get(row[field], row[field] or 'Not specified'), 'value': row['total']}
            for row in rows
        ]
    elif metric_type == 'lead-sources':
        click_counts = dict(
            DealershipClick.objects.filter(dealership=dealership)
            .order_by().values_list('click_type').annotate(total=Count('id'))
        )
        data['click_rows'] = [
            {'label': label, 'value': click_counts.get(key, 0)}
            for key, label in DealershipClick.CLICK_TYPES
        ]
    elif metric_type == 'traffic':
        since = timezone.now() - timedelta(days=30)
        views = CarView.objects.filter(car__dealership=dealership, viewed_at__gte=since)
        enquiries = Enquiry.objects.filter(
            Q(dealership=dealership) | Q(car__dealership=dealership),
            created_at__gte=since,
        )
        data['daily_views'] = list(
            views.order_by().annotate(day=TruncDate('viewed_at')).values('day')
            .annotate(total=Count('id')).order_by('-day')[:31]
        )
        data['daily_enquiries'] = list(
            enquiries.order_by().annotate(day=TruncDate('created_at')).values('day')
            .annotate(total=Count('id')).order_by('-day')[:31]
        )
    elif metric_type == 'top-vehicles':
        data['top_cars'] = list(
            cars.annotate(view_count=Count('views'))
            .filter(view_count__gt=0).order_by('-view_count', 'pk')[:10]
        )
    return data
