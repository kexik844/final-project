from django.contrib import admin
from django.db.models import Prefetch

from .models import Category, Filling, Order, OrderItem, OrderStatus, OrderStatusHistory, PickupPoint, Product


admin.site.site_header = "Кондитерская"
admin.site.site_title = "Кондитерская"
admin.site.index_title = "Управление каталогом и заказами"


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    ordering = ("name",)


@admin.register(Filling)
class FillingAdmin(admin.ModelAdmin):
    list_display = ("name", "ingredients")
    search_fields = ("name", "ingredients")
    ordering = ("name",)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "is_active", "available_fillings")
    search_fields = ("name", "category__name", "description")
    list_filter = ("is_active", "category")
    ordering = ("category__name", "name")
    list_select_related = ("category",)
    autocomplete_fields = ("category",)
    filter_horizontal = ("fillings",)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("fillings")

    @admin.display(description="Доступные начинки")
    def available_fillings(self, obj):
        return ", ".join(filling.name for filling in obj.fillings.all()) or "—"


@admin.register(PickupPoint)
class PickupPointAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "is_active")
    search_fields = ("name", "address")
    list_filter = ("is_active",)
    ordering = ("name",)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    fields = ("product", "quantity", "unit_price", "line_total")
    readonly_fields = ("unit_price", "line_total")
    autocomplete_fields = ("product",)
    extra = 1

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("product")

    def get_extra(self, request, obj=None, **kwargs):
        return 0 if obj else self.extra

    def get_formset(self, request, obj=None, **kwargs):
        if self.has_add_permission(request, obj):
            kwargs.setdefault("min_num", 1)
            kwargs.setdefault("validate_min", True)
        return super().get_formset(request, obj, **kwargs)

    def has_add_permission(self, request, obj=None):
        return (obj is None or obj.status == OrderStatus.NEW) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return (obj is None or obj.status == OrderStatus.NEW) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return (obj is None or obj.status == OrderStatus.NEW) and super().has_delete_permission(request, obj)

    @admin.display(description="Сумма")
    def line_total(self, obj):
        return obj.subtotal if obj.pk else "—"


class OrderHistoryInline(admin.TabularInline):
    model = OrderStatusHistory
    fields = ("previous_status", "status", "changed_by", "changed_at")
    readonly_fields = fields
    extra = 0

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("changed_by")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "pickup_point", "pickup_date", "status", "total_price")
    search_fields = ("=id", "customer__username", "customer__first_name", "pickup_point__name")
    list_filter = ("status", "pickup_point", "pickup_date")
    ordering = ("-created_at", "-pk")
    list_select_related = ("customer", "pickup_point")
    list_per_page = 20
    fields = ("customer", "pickup_point", "pickup_date", "status", "note", "total_price")
    readonly_fields = ("total_price",)
    autocomplete_fields = ("customer", "pickup_point")
    inlines = (OrderItemInline, OrderHistoryInline)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            Prefetch("items", queryset=OrderItem.objects.only("id", "order_id", "quantity", "unit_price"))
        )

    def save_model(self, request, obj, form, change):
        obj.save(changed_by=request.user)

    @admin.display(description="Сумма, ₽", empty_value="—")
    def total_price(self, obj):
        return obj.total if obj and obj.pk else None


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "product", "quantity", "unit_price")
    list_select_related = ("order", "product")
    list_filter = ("product__category",)
    search_fields = ("=order__id", "product__name")
    readonly_fields = ("order", "product", "quantity", "unit_price")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OrderStatusHistory)
class OrderStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("order", "previous_status", "status", "changed_by", "changed_at")
    list_select_related = ("order", "changed_by")
    list_filter = ("status", "changed_at")
    search_fields = ("=order__id", "changed_by__username")
    ordering = ("-changed_at", "-pk")
    readonly_fields = ("order", "previous_status", "status", "changed_by", "changed_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
