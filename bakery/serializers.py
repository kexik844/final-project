from rest_framework import serializers

from .models import Category, Filling, Order, OrderItem, OrderStatusHistory, PickupPoint, Product


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ("id", "name", "slug")
        read_only_fields = fields


class FillingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Filling
        fields = ("id", "name", "ingredients")
        read_only_fields = fields


class ProductSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    fillings = FillingSerializer(many=True, read_only=True)

    class Meta:
        model = Product
        fields = ("id", "name", "description", "category", "fillings", "price", "is_active")
        read_only_fields = fields


class PickupPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = PickupPoint
        fields = ("id", "name", "address", "is_active")
        read_only_fields = fields


class OrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    subtotal = serializers.DecimalField(max_digits=11, decimal_places=2, read_only=True)

    class Meta:
        model = OrderItem
        fields = ("id", "product", "product_name", "quantity", "unit_price", "subtotal")
        read_only_fields = fields


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    changed_by = serializers.CharField(source="changed_by.username", allow_null=True, read_only=True)

    class Meta:
        model = OrderStatusHistory
        fields = ("previous_status", "status", "changed_by", "changed_at")
        read_only_fields = fields


class OrderSerializer(serializers.ModelSerializer):
    customer = serializers.CharField(source="customer.username", read_only=True)
    pickup_point = PickupPointSerializer(read_only=True)
    items = OrderItemSerializer(many=True, read_only=True)
    status_history = OrderStatusHistorySerializer(many=True, read_only=True)
    total = serializers.DecimalField(max_digits=None, decimal_places=2, read_only=True)

    class Meta:
        model = Order
        fields = (
            "id", "customer", "pickup_point", "pickup_date", "status", "note",
            "created_at", "items", "status_history", "total",
        )
        read_only_fields = fields
