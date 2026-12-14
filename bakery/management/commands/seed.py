from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from bakery.models import Category, Filling, Order, OrderItem, OrderStatus, OrderStatusHistory, PickupPoint, Product


DEMO_PASSWORD = "BakeryDemo2026!"
CATEGORIES = {
    "cakes": "Торты",
    "pastries": "Пирожные",
    "cookies": "Печенье",
    "sets": "Подарочные наборы",
}
FILLINGS = (
    ("Ванильный крем", "Сливки, ваниль, сахар"),
    ("Малиновое конфи", "Малина, сахар, пектин"),
    ("Шоколадный ганаш", "Тёмный шоколад, сливки"),
    ("Солёная карамель", "Сливки, карамель, морская соль"),
    ("Лимонный курд", "Лимон, яйца, сливочное масло"),
    ("Фисташковый крем", "Фисташка, сливки, белый шоколад"),
    ("Вишнёвая начинка", "Вишня, сахар, пектин"),
    ("Творожный крем", "Творожный сыр, сливки, сахарная пудра"),
)
PRODUCTS = (
    ("cakes", "Медовик", "Медовые коржи и мягкий творожный крем. Вес 1 кг.", "1850", (7,), True),
    ("cakes", "Шоколадная вишня", "Шоколадный бисквит, вишня и ганаш. Вес 1 кг.", "2250", (2, 6), True),
    ("cakes", "Малина-фисташка", "Фисташковый бисквит и малиновое конфи. Вес 1 кг.", "2450", (1, 5), True),
    ("cakes", "Ванильный бисквит", "Воздушный бисквит с ванильным кремом. Вес 1 кг.", "1950", (0,), True),
    ("pastries", "Эклер ванильный", "Заварное тесто и ванильный крем. 1 шт.", "210", (0,), True),
    ("pastries", "Эклер шоколадный", "Эклер с ганашем и шоколадной глазурью. 1 шт.", "230", (2,), True),
    ("pastries", "Тарталетка лимонная", "Песочная основа, лимонный курд и меренга. 1 шт.", "260", (4,), True),
    ("pastries", "Брауни с карамелью", "Шоколадный брауни и солёная карамель. 1 шт.", "240", (3,), True),
    ("cookies", "Овсяное печенье", "Овсяные хлопья, сливочное масло и изюм. 1 шт.", "85", (), True),
    ("cookies", "Кукис с шоколадом", "Печенье с кусочками тёмного шоколада. 1 шт.", "120", (), True),
    ("cookies", "Сабле лимонное", "Песочное печенье с лимонной цедрой. 1 шт.", "95", (), True),
    ("cookies", "Печенье имбирное", "Имбирь, корица и сахарная глазурь. 1 шт.", "100", (), False),
    ("sets", "Ассорти эклеров", "Шесть эклеров с двумя видами крема.", "1230", (0, 2), True),
    ("sets", "Набор макарон", "Восемь пирожных с разными начинками.", "1450", (1, 4, 5), True),
    ("sets", "Коробка к чаю", "Набор из двенадцати печений трёх видов.", "1050", (), True),
    ("sets", "Коробка мини-десертов", "Девять десертов с тремя начинками.", "1680", (2, 3, 7), True),
)
ACTIVE_FLOW = (
    OrderStatus.CONFIRMED, OrderStatus.PREPARING, OrderStatus.READY, OrderStatus.COMPLETED
)
DEMO_FLOWS = (
    (), ACTIVE_FLOW[:1], ACTIVE_FLOW[:2], ACTIVE_FLOW[:3],
    ACTIVE_FLOW, (OrderStatus.CANCELLED,), (),
    (*ACTIVE_FLOW[:2], OrderStatus.CANCELLED), ACTIVE_FLOW[:1],
    ACTIVE_FLOW, ACTIVE_FLOW[:2], ACTIVE_FLOW[:3],
)
MANAGER_PERMISSIONS = (
    "view_category", "view_filling",
    "view_product", "add_product", "change_product",
    "view_pickuppoint",
    "view_order", "add_order", "change_order",
    "view_orderitem", "add_orderitem", "change_orderitem", "delete_orderitem",
    "view_orderstatushistory",
)


def demo_account(username, name, *, is_staff=False, is_superuser=False, group=None):
    account, created = get_user_model().objects.get_or_create(
        username=username,
        defaults={"first_name": name, "is_staff": is_staff, "is_superuser": is_superuser},
    )
    if created:
        account.set_password(DEMO_PASSWORD)
        account.save(update_fields=["password"])
        if group is not None:
            account.groups.add(group)
    return account


class Command(BaseCommand):
    help = "Наполняет локальную базу демонстрационным каталогом, заказами и тестовыми ролями."

    @transaction.atomic
    def handle(self, *args, **options):
        manager_group, _ = Group.objects.get_or_create(name="Кондитерская: менеджер")
        customer_group, _ = Group.objects.get_or_create(name="Кондитерская: покупатель")
        manager_group.permissions.set(
            Permission.objects.filter(content_type__app_label="bakery", codename__in=MANAGER_PERMISSIONS)
            | Permission.objects.filter(content_type__app_label="auth", codename="view_user")
        )
        demo_account("bakery_admin", "Администратор", is_staff=True, is_superuser=True)
        manager = demo_account("bakery_manager", "Менеджер", is_staff=True, group=manager_group)
        customers = (
            demo_account("bakery_anna", "Анна", group=customer_group),
            demo_account("bakery_ilya", "Илья", group=customer_group),
            demo_account("bakery_daria", "Дарья", group=customer_group),
        )

        categories = {
            slug: Category.objects.get_or_create(slug=slug, defaults={"name": name})[0]
            for slug, name in CATEGORIES.items()
        }
        fillings = [
            Filling.objects.get_or_create(name=name, defaults={"ingredients": ingredients})[0]
            for name, ingredients in FILLINGS
        ]
        products = []
        for slug, name, description, price, filling_indices, active in PRODUCTS:
            product, created = Product.objects.get_or_create(
                category=categories[slug],
                name=name,
                defaults={"description": description, "price": Decimal(price), "is_active": active},
            )
            if created:
                product.fillings.set(fillings[index] for index in filling_indices)
            if product.is_active:
                products.append(product)

        points = []
        for name, address, active in (
            ("Центр", "Альметьевск, ул. Ленина, 24", True),
            ("Юность", "Альметьевск, ул. Белоглазова, 38", True),
            ("Старый пункт", "Альметьевск, ул. Чехова, 12", False),
        ):
            point, _ = PickupPoint.objects.get_or_create(
                name=name, defaults={"address": address, "is_active": active}
            )
            if point.is_active:
                points.append(point)

        today = timezone.localdate()
        for index, flow in enumerate(DEMO_FLOWS):
            customer = customers[index % len(customers)]
            note = f"Демо-заказ {index + 1:02d}. Самовывоз."
            if Order.objects.filter(customer=customer, note=note).exists():
                continue

            order = Order(
                customer=customer, pickup_point=points[index % len(points)],
                pickup_date=today + timedelta(days=index % 6), note=note,
            )
            order.save(changed_by=customer)
            OrderItem.objects.create(order=order, product=products[index], quantity=1)
            OrderItem.objects.create(
                order=order, product=products[(index + 6) % len(products)],
                quantity=30 if index == 0 else index % 4 + 1,
            )
            for status in flow:
                order.status = status
                order.save(changed_by=manager, update_fields=["status"])

        models = (Category, Filling, PickupPoint, Product, Order, OrderItem, OrderStatusHistory)
        counts = ", ".join(f"{model.__name__}: {model.objects.count()}" for model in models)
        count = sum(model.objects.count() for model in models)
        self.stdout.write(self.style.SUCCESS(f"Предметных записей: {count} ({counts})."))
