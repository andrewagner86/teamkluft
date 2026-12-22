from django.db.models import Sum

from .models import Order, OrderItem
from .services import current_round


def shop(request):
    """Laufende Sammelbestellung und Anzahl im Warenkorb für den Seitenkopf."""
    if not (request.user.is_authenticated and request.user.is_member):
        return {}
    order_round = current_round()
    count = 0
    if order_round:
        count = (
            OrderItem.objects.filter(
                order__order_round=order_round, order__user=request.user, order__status=Order.Status.DRAFT
            ).aggregate(n=Sum("quantity"))["n"]
            or 0
        )
    return {"current_round": order_round, "cart_count": count}
