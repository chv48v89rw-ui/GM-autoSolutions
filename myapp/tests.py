from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from .models import Car, Dealership
from .services.car_search_service import get_car_recommendations_context
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from .analytics import dealership_analytics_data, dealership_metric_data
from .owner import owner_dashboard_data
from .models import CarView, DealershipClick, DealershipReview, Enquiry, Favorite, UserProfile


class CarSearchServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='dealer', email='dealer@example.com', password='pass1234')
        self.dealership = Dealership.objects.create(
            user=self.user,
            company_name='GM Motors',
            description='Reliable dealership',
            email='info@gmmotors.example',
            phone_number='0712345678',
            location='Nairobi',
            address='Nairobi CBD',
            business_certificate=SimpleUploadedFile('certificate.pdf', b'certificate', content_type='application/pdf'),
            is_approved=True,
            is_verified=True,
            rating=4.8,
        )

    def test_get_car_recommendations_context_matches_feature_and_inventory_code(self):
        Car.objects.create(
            dealership=self.dealership,
            title='2021 Toyota Prado',
            inventory_code='GM1234',
            make='Toyota',
            model='Prado',
            variant='TX',
            year=2021,
            price=Decimal('4500000.00'),
            mileage=12000,
            fuel_type='diesel',
            transmission='automatic',
            condition='used_locally',
            color='White',
            exterior_color='Pearl White',
            interior_color='Black',
            seat_material='Leather',
            interior_trim='Wood',
            seats=7,
            engine_size='2.8',
            doors=4,
            body_type='suv',
            previous_owners=1,
            number_of_keys=2,
            fuel_economy_combined='12',
            description='Very clean family SUV with full service history.',
            features='Sunroof, Leather Seats, Parking Sensors, Reverse Camera',
            is_approved=True,
            is_sold=False,
        )

        context = get_car_recommendations_context('sunroof and inventory code GM1234')

        self.assertIn('GM1234', context)
        self.assertIn('Sunroof', context)
        self.assertIn('Toyota', context)
        self.assertIn('Prado', context)


class OwnerDashboardTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.owner = User.objects.create_superuser('owner', 'owner@example.com', 'owner-pass-123')
        self.buyer = User.objects.create_user('buyer1', password='pass1234')
        UserProfile.objects.create(user=self.buyer, user_type='buyer')
        self.dealer_user = User.objects.create_user('dealer1', password='pass1234')
        UserProfile.objects.create(user=self.dealer_user, user_type='dealership')
        self.dealership = Dealership.objects.create(
            user=self.dealer_user, company_name='Example Motors', description='Cars',
            email='d@example.com', phone_number='0712345678', location='Nairobi', address='Nairobi',
        )

    def test_dashboard_is_hidden_from_everyone_but_the_owner(self):
        url = reverse('owner_dashboard')
        self.assertEqual(self.client.get(url).status_code, 404)
        for user in (self.buyer, self.dealer_user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_owner_login_rejects_non_superusers_and_locks_out(self):
        url = reverse('owner_login')
        response = self.client.post(url, {'username': 'buyer1', 'password': 'pass1234'})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get(reverse('owner_dashboard')).status_code, 404)
        for _ in range(4):
            self.client.post(url, {'username': 'owner', 'password': 'wrong'})
        locked = self.client.post(url, {'username': 'owner', 'password': 'owner-pass-123'})
        self.assertEqual(locked.status_code, 429)
        self.assertEqual(self.client.get(reverse('owner_dashboard')).status_code, 404)

    def test_owner_can_sign_in_and_out(self):
        response = self.client.post(reverse('owner_login'), {'username': 'owner', 'password': 'owner-pass-123'})
        self.assertRedirects(response, reverse('owner_dashboard'))
        self.assertEqual(self.client.get(reverse('owner_logout')).status_code, 405)
        self.client.post(reverse('owner_logout'))
        self.assertEqual(self.client.get(reverse('owner_dashboard')).status_code, 404)

    def test_statistics_and_fixed_query_count(self):
        now = timezone.now()
        UserProfile.objects.filter(user=self.buyer).update(last_seen=now)
        UserProfile.objects.filter(user=self.dealer_user).update(last_seen=now - timedelta(hours=3))
        car = Car.objects.create(
            dealership=self.dealership, title='Example car', make='Toyota', model='Prado', year=2020,
            price=Decimal('1000000'), mileage=1, fuel_type='diesel', transmission='automatic',
            condition='used_locally', color='White', description='x', features='', is_approved=True,
        )
        CarView.objects.create(car=car, ip_address='10.0.0.1')
        CarView.objects.create(car=car, ip_address='10.0.0.1')
        CarView.objects.create(car=car, ip_address='10.0.0.2')
        Enquiry.objects.create(car=car, dealership=self.dealership, buyer_name='B', buyer_email='b@e.com', buyer_phone='1', message='Hi')

        with self.assertNumQueries(15):
            data = owner_dashboard_data()
        for _ in range(10):
            CarView.objects.create(car=car, ip_address='10.0.0.3')
        with self.assertNumQueries(15):
            owner_dashboard_data()

        self.assertEqual((data['people']['buyers'], data['people']['dealer_users']), (1, 1))
        self.assertEqual((data['people']['now_buyers'], data['people']['now_dealers']), (1, 0))
        self.assertEqual((data['people']['day_buyers'], data['people']['day_dealers']), (1, 1))
        self.assertEqual(data['dealerships']['pending'], 1)
        self.assertEqual(data['attention']['dealerships'], 1)
        self.assertEqual((data['views']['today'], data['views']['visitors_now']), (3, 2))
        self.assertEqual(data['enquiries']['unanswered'], 1)
        self.assertEqual(data['cars']['live'], 1)
        self.assertEqual(data['top_cars'][0].recent_views, 3)

    def test_last_seen_is_recorded_once_per_interval(self):
        self.client.force_login(self.buyer)
        self.client.get(reverse('home'))
        first = UserProfile.objects.get(user=self.buyer).last_seen
        self.assertIsNotNone(first)
        self.client.get(reverse('home'))
        self.assertEqual(UserProfile.objects.get(user=self.buyer).last_seen, first)


class DealershipAnalyticsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='analytics-dealer', password='pass1234')
        UserProfile.objects.create(user=self.user, user_type='dealership')
        self.dealer = Dealership.objects.create(
            user=self.user, company_name='Example Motors', description='Cars',
            email='dealer@example.com', phone_number='0712345678',
            location='Nairobi', address='Nairobi',
        )
        self.buyer = User.objects.create_user(username='analytics-buyer')
        self.other_user = User.objects.create_user(username='other-dealer')
        self.other_dealer = Dealership.objects.create(
            user=self.other_user, company_name='Other Motors', description='Cars',
            email='other@example.com', phone_number='0712345678',
            location='Nairobi', address='Nairobi',
        )

    def make_car(self, dealer, **values):
        defaults = dict(
            dealership=dealer, title='Example car', make='Toyota', model='Prado',
            year=2020, price=Decimal('1000000'), mileage=1000, fuel_type='diesel',
            transmission='automatic', condition='used_locally', color='White',
            description='Example', features='', is_approved=True,
        )
        defaults.update(values)
        return Car.objects.create(**defaults)

    def test_summary_counts_owned_records_and_correct_statuses(self):
        car = self.make_car(self.dealer)
        self.make_car(self.dealer, is_approved=False, submitted_for_review=False)
        self.make_car(self.dealer, is_approved=False, submitted_for_review=True)
        self.make_car(self.dealer, is_sold=True)
        other_car = self.make_car(self.other_dealer)
        CarView.objects.create(car=car)
        old_view = CarView.objects.create(car=car)
        CarView.objects.filter(pk=old_view.pk).update(viewed_at=timezone.now() - timedelta(days=40))
        CarView.objects.create(car=other_car)
        Favorite.objects.create(user=self.buyer, car=car)
        Enquiry.objects.create(dealership=self.dealer, car=car, buyer_name='Buyer', buyer_email='b@example.com', buyer_phone='123', message='Hi')
        Enquiry.objects.create(car=car, buyer_name='Buyer', buyer_email='b@example.com', buyer_phone='123', message='Hi')
        Enquiry.objects.create(dealership=self.other_dealer, buyer_name='Other', buyer_email='o@example.com', buyer_phone='123', message='Hi')
        DealershipReview.objects.create(dealership=self.dealer, buyer=self.buyer, rating=4, comment='Good', is_approved=True)
        DealershipReview.objects.create(dealership=self.dealer, buyer=self.buyer, rating=1, comment='Pending', is_approved=False)
        DealershipClick.objects.create(dealership=self.dealer, click_type='website')
        DealershipClick.objects.create(dealership=self.dealer, click_type='whatsapp')

        with self.assertNumQueries(6):
            data = dealership_analytics_data(self.dealer)

        self.assertEqual([data['inventory'][key] for key in ('total', 'active', 'drafts', 'pending', 'sold')], [4, 1, 1, 1, 1])
        self.assertEqual(data['inventory']['active_value'], Decimal('1000000'))
        self.assertEqual(data['views'], {'total': 2, 'recent': 1})
        self.assertEqual(data['enquiries']['total'], 2)
        self.assertEqual(data['favorites'], 1)
        self.assertEqual(data['reviews']['average'], 4)
        self.assertEqual(dealership_metric_data(self.dealer, 'top-vehicles')['top_cars'][0].view_count, 2)
        click_rows = dealership_metric_data(self.dealer, 'lead-sources')['click_rows']
        self.assertEqual({row['label']: row['value'] for row in click_rows}['WhatsApp Click'], 1)
        self.assertEqual(dealership_metric_data(self.dealer, 'traffic')['daily_views'][0]['total'], 1)

    def test_pages_render_and_restrict_access(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse('dealership_analytics')), 'Not yet rated')
        self.assertEqual(self.client.get(reverse('dealership_more_metrics')).status_code, 200)
        for slug in ('traffic', 'make-distribution', 'lead-sources', 'fuel-types', 'body-types', 'transmissions', 'conditions', 'top-vehicles'):
            self.assertEqual(self.client.get(reverse('dealership_more_metrics_detail', args=[slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse('dealership_more_metrics_detail', args=['invalid'])).status_code, 404)
        self.client.force_login(self.buyer)
        self.assertRedirects(self.client.get(reverse('dealership_analytics')), reverse('home'))

    def test_whatsapp_click_is_recorded_separately(self):
        url = reverse('track_dealership_click', args=[self.dealer.pk])
        self.assertEqual(self.client.get(url, {'type': 'whatsapp'}).status_code, 200)
        self.assertEqual(self.client.get(url, {'type': 'invalid'}).status_code, 400)
        self.assertEqual(list(DealershipClick.objects.values_list('click_type', flat=True)), ['whatsapp'])

    def test_query_count_does_not_grow_with_inventory(self):
        for _ in range(12):
            CarView.objects.create(car=self.make_car(self.dealer))
        with self.assertNumQueries(6):
            dealership_analytics_data(self.dealer)
        with self.assertNumQueries(1):
            top = dealership_metric_data(self.dealer, 'top-vehicles')['top_cars']
        self.assertEqual(len(top), 10)
