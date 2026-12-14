from django.db.models import Prefetch

from .models import Order, OrderItem, OrderStatusHistory, Product


def products_for_serialization():
    return Product.objects.select_related("category").prefetch_related("fillings")


def orders_for_serialization():
    return Order.objects.select_related("customer", "pickup_point").prefetch_related(
        Prefetch("items", queryset=OrderItem.objects.select_related("product")),
        Prefetch("status_history", queryset=OrderStatusHistory.objects.select_related("changed_by")),
    )
