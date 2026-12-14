from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.utils import timezone


MIN_PRICE = Decimal("0.01")
MAX_QUANTITY = 30


class Category(models.Model):
    name = models.CharField("название", max_length=80, unique=True)
    slug = models.SlugField("код", max_length=80, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "категория"
        verbose_name_plural = "категории"

    def __str__(self):
        return self.name


class Filling(models.Model):
    name = models.CharField("название", max_length=100, unique=True)
    ingredients = models.CharField("состав", max_length=240)

    class Meta:
        ordering = ["name"]
        verbose_name = "начинка"
        verbose_name_plural = "начинки"

    def __str__(self):
        return self.name


class Product(models.Model):
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="products", verbose_name="категория"
    )
    name = models.CharField("название", max_length=120)
    description = models.TextField("описание")
    fillings = models.ManyToManyField(
        Filling, related_name="products", blank=True, verbose_name="доступные начинки"
    )
    price = models.DecimalField(
        "цена за единицу", max_digits=9, decimal_places=2,
        validators=[MinValueValidator(MIN_PRICE)],
    )
    is_active = models.BooleanField("есть в продаже", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "изделие"
        verbose_name_plural = "изделия"
        constraints = [
            models.UniqueConstraint(
                fields=["category", "name"],
                name="bakery_product_category_name_uniq",
                violation_error_message="В этой категории уже есть изделие с таким названием.",
            ),
            models.CheckConstraint(
                condition=models.Q(price__gte=MIN_PRICE), name="bakery_product_price_positive"
            ),
        ]
        indexes = [
            models.Index(fields=["is_active", "category"], name="bakery_product_active_cat_idx")
        ]

    def __str__(self):
        return self.name


class PickupPoint(models.Model):
    name = models.CharField("название", max_length=100, unique=True)
    address = models.CharField("адрес", max_length=240)
    is_active = models.BooleanField("работает", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "пункт выдачи"
        verbose_name_plural = "пункты выдачи"

    def __str__(self):
        return self.name


class OrderStatus(models.TextChoices):
    NEW = "new", "Новый"
    CONFIRMED = "confirmed", "Подтверждён"
    PREPARING = "preparing", "В работе"
    READY = "ready", "Готов к выдаче"
    COMPLETED = "completed", "Выдан"
    CANCELLED = "cancelled", "Отменён"


STATUS_TRANSITIONS = {
    OrderStatus.NEW: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.PREPARING, OrderStatus.CANCELLED},
    OrderStatus.PREPARING: {OrderStatus.READY, OrderStatus.CANCELLED},
    OrderStatus.READY: {OrderStatus.COMPLETED, OrderStatus.CANCELLED},
}


class Order(models.Model):
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="bakery_orders",
        verbose_name="покупатель",
    )
    pickup_point = models.ForeignKey(
        PickupPoint, on_delete=models.PROTECT, related_name="orders", verbose_name="пункт выдачи"
    )
    pickup_date = models.DateField("дата выдачи")
    status = models.CharField(
        "статус", max_length=12, choices=OrderStatus.choices, default=OrderStatus.NEW
    )
    note = models.CharField("комментарий", max_length=300, blank=True)
    created_at = models.DateTimeField("создан", auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "заказ"
        verbose_name_plural = "заказы"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=OrderStatus.values), name="bakery_order_status_valid"
            )
        ]
        indexes = [
            models.Index(fields=["status", "pickup_date"], name="bakery_order_status_date_idx"),
            models.Index(fields=["customer", "-created_at"], name="bakery_order_customer_date_idx"),
        ]

    def __str__(self):
        return f"Заказ №{self.pk}" if self.pk else "Новый заказ"

    @property
    def total(self):
        return sum((item.subtotal for item in self.items.all()), Decimal("0.00"))

    def clean(self):
        previous = None
        if not self._state.adding:
            previous = type(self).objects.using(self._state.db).filter(pk=self.pk).first()

        errors = {}
        if self.pickup_date and (previous is None or self.pickup_date != previous.pickup_date):
            if self.pickup_date < timezone.localdate():
                errors["pickup_date"] = "Дата выдачи не может быть в прошлом."

        if self.pickup_point_id and (
            previous is None or self.pickup_point_id != previous.pickup_point_id
        ):
            if PickupPoint.objects.filter(pk=self.pickup_point_id, is_active=False).exists():
                errors["pickup_point"] = "Выберите работающий пункт выдачи."

        if previous is None:
            if self.status != OrderStatus.NEW:
                errors["status"] = "Новый заказ должен иметь статус «Новый»."
        elif self.status != previous.status:
            if self.status not in STATUS_TRANSITIONS.get(previous.status, set()):
                errors["status"] = (
                    f"Из статуса «{previous.get_status_display()}» "
                    f"нельзя перейти в «{self.get_status_display()}»."
                )
            elif self.status == OrderStatus.CONFIRMED and not self.items.exists():
                errors["status"] = "Чтобы подтвердить заказ, добавьте хотя бы одно изделие."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, changed_by=None, **kwargs):
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and not update_fields:
            return

        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        kwargs["using"] = database
        with transaction.atomic(using=database):
            previous_status = None
            if not self._state.adding:
                previous_status = (
                    type(self).objects.using(database).select_for_update()
                    .values_list("status", flat=True).get(pk=self.pk)
                )
            self.full_clean()
            super().save(*args, **kwargs)
            status_saved = update_fields is None or "status" in update_fields
            if previous_status is None or (status_saved and self.status != previous_status):
                OrderStatusHistory.objects.using(database).create(
                    order=self,
                    previous_status=previous_status or "",
                    status=self.status,
                    changed_by=changed_by,
                )


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="items", verbose_name="заказ"
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="order_items", verbose_name="изделие"
    )
    quantity = models.PositiveSmallIntegerField(
        "количество", default=1,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_QUANTITY)],
    )
    unit_price = models.DecimalField(
        "цена за единицу", max_digits=9, decimal_places=2, editable=False,
        validators=[MinValueValidator(MIN_PRICE)],
    )

    class Meta:
        ordering = ["pk"]
        verbose_name = "позиция заказа"
        verbose_name_plural = "позиции заказов"
        constraints = [
            models.UniqueConstraint(
                fields=["order", "product"],
                name="bakery_order_product_uniq",
                violation_error_message="Это изделие уже добавлено в заказ.",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1, quantity__lte=MAX_QUANTITY),
                name="bakery_item_quantity_range",
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=MIN_PRICE), name="bakery_item_price_positive"
            ),
        ]

    def __str__(self):
        return f"{self.product} × {self.quantity}"

    @property
    def subtotal(self):
        return self.quantity * self.unit_price

    def clean(self):
        previous = None
        if not self._state.adding:
            previous = type(self).objects.using(self._state.db).filter(pk=self.pk).first()

        errors = {}
        if previous and self.order_id != previous.order_id:
            errors["order"] = "Нельзя перенести позицию в другой заказ."
        if self.order_id and Order.objects.filter(pk=self.order_id).exclude(status=OrderStatus.NEW).exists():
            errors["order"] = "Изделия можно изменять только в новом заказе."
        if self.product_id:
            if previous is None or self.product_id != previous.product_id:
                product = Product.objects.filter(pk=self.product_id).first()
                if product is not None:
                    if not product.is_active:
                        errors["product"] = "Изделие снято с продажи."
                    self.unit_price = product.price
            else:
                self.unit_price = previous.unit_price

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        kwargs["using"] = database
        with transaction.atomic(using=database):
            if self.order_id:
                order = (
                    Order.objects.using(database).select_for_update()
                    .filter(pk=self.order_id).first()
                )
                if order is not None:
                    self.order = order
            self.full_clean()
            update_fields = kwargs.get("update_fields")
            if update_fields and ({"product", "product_id"} & set(update_fields)):
                kwargs["update_fields"] = {*update_fields, "unit_price"}
            super().save(*args, **kwargs)


class OrderStatusHistory(models.Model):
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="status_history", verbose_name="заказ"
    )
    previous_status = models.CharField(
        "предыдущий статус", max_length=12, choices=OrderStatus.choices, blank=True
    )
    status = models.CharField("новый статус", max_length=12, choices=OrderStatus.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="bakery_status_changes",
        null=True,
        blank=True,
        verbose_name="кто изменил",
    )
    changed_at = models.DateTimeField("время изменения", auto_now_add=True)

    class Meta:
        ordering = ["changed_at", "pk"]
        verbose_name = "запись журнала статусов"
        verbose_name_plural = "журнал статусов"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=OrderStatus.values, previous_status__in=["", *OrderStatus.values]),
                name="bakery_history_statuses_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(previous_status=models.F("status")),
                name="bakery_history_status_changed",
            ),
        ]

    def __str__(self):
        return f"{self.order} · {self.get_status_display()}"
