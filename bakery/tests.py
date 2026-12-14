from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Category, Filling, Order, OrderItem, OrderStatus, OrderStatusHistory, PickupPoint, Product
from .querysets import orders_for_serialization, products_for_serialization
from .serializers import OrderSerializer, ProductSerializer


class CatalogOrderData(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.customer = user_model.objects.create_user(username="customer")
        cls.manager = user_model.objects.create_user(username="manager")
        cls.category = Category.objects.create(name="Торты", slug="cakes")
        cls.filling = Filling.objects.create(name="Лимонный курд", ingredients="Лимон, сахар, яйца")
        cls.pickup = PickupPoint.objects.create(name="Центр", address="ул. Ленина, 24")
        cls.product = Product.objects.create(
            category=cls.category, name="Медовик",
            description="Медовые коржи", price=Decimal("1250.00"),
        )
        cls.product.fillings.add(cls.filling)
        cls.order = Order.objects.create(
            customer=cls.customer, pickup_point=cls.pickup, pickup_date=timezone.localdate(),
        )

    def add_item(self, quantity=1):
        return OrderItem.objects.create(order=self.order, product=self.product, quantity=quantity)


class ModelTests(CatalogOrderData):
    def test_related_objects_and_order_total(self):
        item = self.add_item(quantity=2)
        self.assertEqual(self.category.products.get(), self.product)
        self.assertEqual(self.filling.products.get(), self.product)
        self.assertEqual(self.customer.bakery_orders.get(), self.order)
        self.assertEqual(self.pickup.orders.get(), self.order)
        self.assertEqual(self.order.items.get(), item)
        self.assertEqual(self.order.total, Decimal("2500.00"))

    def test_category_slug_unique_at_database_level(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Category.objects.create(name="Другие торты", slug=self.category.slug)

    def test_category_and_product_name_unique_at_database_level(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.create(
                category=self.category, name=self.product.name,
                description="Дубликат", price=Decimal("30.00"),
            )

    def test_same_product_name_allowed_in_another_category(self):
        category = Category.objects.create(name="Пирожные", slug="pastries")
        product = Product.objects.create(
            category=category, name=self.product.name, description="Порция", price=Decimal("180"),
        )
        self.assertEqual(Product.objects.filter(name=product.name).count(), 2)

    def test_order_and_product_unique_at_database_level(self):
        self.add_item()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.objects.bulk_create([
                OrderItem(order=self.order, product=self.product, quantity=2, unit_price=self.product.price),
            ])
        self.assertEqual(self.order.items.count(), 1)

    def test_product_price_must_be_positive(self):
        self.product.price = Decimal("0.00")
        with self.assertRaises(ValidationError) as error:
            self.product.full_clean()
        self.assertIn("price", error.exception.message_dict)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=self.product.pk).update(price=Decimal("0.00"))
        self.product.price = Decimal("0.01")
        self.product.full_clean()

    def test_item_quantity_outside_range_is_rejected(self):
        for quantity in (0, 31):
            with self.subTest(quantity=quantity):
                with self.assertRaises(ValidationError) as error:
                    self.add_item(quantity=quantity)
                self.assertIn("quantity", error.exception.message_dict)

    def test_boundary_quantities_and_database_check(self):
        item = self.add_item()
        self.assertEqual(item.quantity, 1)
        item.quantity = 30
        item.save(update_fields=["quantity"])
        self.assertEqual(self.order.items.get().quantity, 30)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.order.items.update(quantity=31)

    def test_past_date_is_rejected_for_new_order(self):
        with self.assertRaises(ValidationError) as error:
            Order.objects.create(
                customer=self.customer, pickup_point=self.pickup,
                pickup_date=timezone.localdate() - timedelta(days=1),
            )
        self.assertIn("pickup_date", error.exception.message_dict)

    def test_historical_pickup_date_does_not_block_status_change(self):
        self.add_item()
        yesterday = timezone.localdate() - timedelta(days=1)
        Order.objects.filter(pk=self.order.pk).update(pickup_date=yesterday)
        self.order.refresh_from_db()
        self.order.status = OrderStatus.CONFIRMED
        self.order.save(update_fields=["status"])
        self.assertEqual(self.order.status_history.last().status, OrderStatus.CONFIRMED)
        self.assertEqual(Order.objects.get(pk=self.order.pk).pickup_date, yesterday)

    def test_disabled_pickup_point_is_rejected_for_new_order(self):
        self.pickup.is_active = False
        self.pickup.save(update_fields=["is_active"])
        with self.assertRaises(ValidationError) as error:
            Order.objects.create(
                customer=self.customer, pickup_point=self.pickup, pickup_date=timezone.localdate(),
            )
        self.assertIn("pickup_point", error.exception.message_dict)

    def test_inactive_product_is_rejected_for_new_line(self):
        self.product.is_active = False
        self.product.save(update_fields=["is_active"])
        with self.assertRaises(ValidationError) as error:
            self.add_item()
        self.assertIn("product", error.exception.message_dict)

    def test_saved_item_price_survives_catalog_price_change(self):
        item = self.add_item(quantity=3)
        self.product.price = Decimal("1500.00")
        self.product.save(update_fields=["price"])
        item.quantity = 4
        item.save(update_fields=["quantity"])
        item.refresh_from_db()
        self.assertEqual(item.unit_price, Decimal("1250.00"))
        self.assertEqual(item.subtotal, Decimal("5000.00"))

    def test_status_changes_are_logged_once_with_actor(self):
        self.add_item()
        self.order.status = OrderStatus.CONFIRMED
        self.order.save(changed_by=self.manager, update_fields=["status"])
        self.order.save(changed_by=self.manager, update_fields=["status"])
        initial, transition = self.order.status_history.all()
        self.assertEqual((initial.previous_status, initial.status), ("", OrderStatus.NEW))
        self.assertEqual((transition.previous_status, transition.status), (OrderStatus.NEW, OrderStatus.CONFIRMED))
        self.assertEqual(transition.changed_by, self.manager)
        self.manager.delete()
        transition.refresh_from_db()
        self.assertIsNone(transition.changed_by)

    def test_empty_confirmation_and_status_skip_are_rejected(self):
        for status in (OrderStatus.CONFIRMED, OrderStatus.READY):
            with self.subTest(status=status):
                self.order.status = status
                with self.assertRaises(ValidationError) as error:
                    self.order.save(update_fields=["status"])
                self.assertIn("status", error.exception.message_dict)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.NEW)
        self.assertEqual(self.order.status_history.count(), 1)

    def test_order_status_and_history_are_saved_atomically(self):
        self.add_item()
        self.order.status = OrderStatus.CONFIRMED
        self.manager.pk = -1
        self.manager._state.adding = False
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.order.save(changed_by=self.manager)
                transaction.get_connection().check_constraints()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.NEW)
        self.assertEqual(self.order.status_history.count(), 1)

    def test_confirmed_order_items_are_not_editable(self):
        item = self.add_item()
        self.order.status = OrderStatus.CONFIRMED
        self.order.save(update_fields=["status"])
        item.quantity = 2
        with self.assertRaises(ValidationError) as error:
            item.save()
        self.assertIn("order", error.exception.message_dict)

    def test_protect_prevents_deletion_of_objects_used_by_orders(self):
        self.add_item()
        for instance in (self.product, self.category, self.pickup, self.customer):
            with self.subTest(model=type(instance).__name__):
                with self.assertRaises(ProtectedError):
                    instance.delete()

    def test_deleting_order_cascades_to_items_and_history(self):
        self.add_item()
        order_id = self.order.pk
        self.order.delete()
        self.assertFalse(OrderItem.objects.filter(order_id=order_id).exists())
        self.assertFalse(OrderStatusHistory.objects.filter(order_id=order_id).exists())


class AdminTests(CatalogOrderData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = get_user_model().objects.create_superuser(username="admin")

    def setUp(self):
        self.client.force_login(self.admin)

    def product_data(self, price):
        return {
            "category": self.category.pk, "name": self.product.name,
            "description": self.product.description, "price": price, "is_active": "on",
            "fillings": [self.filling.pk], "_save": "1",
        }

    def order_data(self, pickup_date):
        return {
            "customer": self.customer.pk,
            "pickup_point": self.pickup.pk,
            "pickup_date": pickup_date.isoformat(),
            "status": OrderStatus.NEW,
            "note": "К четырём часам",
            "items-TOTAL_FORMS": "1",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "1",
            "items-MAX_NUM_FORMS": "1000",
            "items-0-product": self.product.pk,
            "items-0-quantity": "2",
            "status_history-TOTAL_FORMS": "0",
            "status_history-INITIAL_FORMS": "0",
            "status_history-MIN_NUM_FORMS": "0",
            "status_history-MAX_NUM_FORMS": "0",
            "_save": "1",
        }

    def test_admin_rejects_non_positive_price_and_preserves_product(self):
        url = reverse("admin:bakery_product_change", args=[self.product.pk])
        response = self.client.post(url, self.product_data("0"))
        self.assertIn("price", response.context["adminform"].form.errors)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal("1250.00"))

    def test_admin_rejects_past_date_and_does_not_create_orphan_items(self):
        response = self.client.post(
            reverse("admin:bakery_order_add"),
            self.order_data(timezone.localdate() - timedelta(days=1)),
        )
        self.assertIn("pickup_date", response.context["adminform"].form.errors)
        self.assertEqual(Order.objects.count(), 1)
        self.assertFalse(OrderItem.objects.exists())

    def test_admin_saves_new_order_with_line_and_logs_transition(self):
        url = reverse("admin:bakery_order_add")
        response = self.client.post(url, self.order_data(timezone.localdate()))
        self.assertEqual(response.status_code, 302)
        added_order = Order.objects.get(note="К четырём часам")
        item = added_order.items.get()
        self.assertEqual(item.quantity, 2)
        self.assertEqual(added_order.status_history.get().changed_by, self.admin)

        updated = {
            **self.order_data(added_order.pickup_date),
            "status": OrderStatus.CONFIRMED,
            "items-INITIAL_FORMS": "1",
            "items-0-id": item.pk,
            "items-0-order": added_order.pk,
            "status_history-TOTAL_FORMS": "1",
            "status_history-INITIAL_FORMS": "1",
            "status_history-0-id": added_order.status_history.get().pk,
        }
        response = self.client.post(reverse("admin:bakery_order_change", args=[added_order.pk]), updated)
        self.assertEqual(response.status_code, 302)
        added_order.refresh_from_db()
        self.assertEqual(added_order.status, OrderStatus.CONFIRMED)
        self.assertEqual(added_order.status_history.last().changed_by, self.admin)
        self.assertEqual(added_order.total, Decimal("2500.00"))

    def test_admin_blocks_deleting_sold_product(self):
        self.add_item()
        response = self.client.post(
            reverse("admin:bakery_product_delete", args=[self.product.pk]), {"post": "yes"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["protected"])
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())


class SerializationAndSeedTests(CatalogOrderData):
    def test_products_serialize_related_fields_in_two_queries(self):
        with self.assertNumQueries(2):
            data = ProductSerializer(products_for_serialization(), many=True).data
        self.assertEqual(data[0]["category"]["slug"], "cakes")
        self.assertEqual(data[0]["fillings"][0]["name"], self.filling.name)

    def test_orders_serialize_items_totals_and_history_in_three_queries(self):
        self.add_item(quantity=2)
        with self.assertNumQueries(3):
            data = OrderSerializer(orders_for_serialization(), many=True).data
        self.assertEqual(data[0]["items"][0]["subtotal"], "2500.00")
        self.assertEqual(data[0]["total"], "2500.00")
        self.assertEqual(data[0]["status_history"][0]["status"], OrderStatus.NEW)

    def test_seed_is_repeatable_and_creates_three_roles(self):
        output = StringIO()
        call_command("seed", stdout=output)
        counts = [Order.objects.count(), OrderItem.objects.count(), OrderStatusHistory.objects.count()]
        self.assertGreaterEqual(sum(counts), 40)
        call_command("seed", stdout=output)
        self.assertEqual(counts, [Order.objects.count(), OrderItem.objects.count(), OrderStatusHistory.objects.count()])
        users = get_user_model().objects
        self.assertTrue(users.get(username="bakery_admin").is_superuser)
        manager = users.get(username="bakery_manager")
        self.assertTrue(manager.has_perm("bakery.change_order"))
        self.assertFalse(manager.has_perm("bakery.delete_order"))
        buyer = users.get(username="bakery_anna")
        self.assertFalse(buyer.is_staff)
        self.assertTrue(buyer.bakery_orders.exists())
