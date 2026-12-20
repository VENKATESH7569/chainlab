"""Integer amounts in and out of human units, with no floats anywhere."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from chainlab.errors import ValidationError


def format_units(amount: int, decimals: int, *, places: int | None = None) -> str:
    """Render an integer amount as a decimal string, trimming trailing zeros."""
    if not isinstance(amount, int):
        raise ValidationError("amounts are integers in the smallest unit")
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    whole, fraction = divmod(amount, 10**decimals)
    if fraction == 0:
        return f"{sign}{whole}"
    text = f"{fraction:0{decimals}d}".rstrip("0")
    if places is not None:
        text = text[:places].rstrip("0")
    return f"{sign}{whole}.{text}" if text else f"{sign}{whole}"


def parse_units(text: str, decimals: int) -> int:
    """Parse a decimal string into the smallest unit, refusing excess precision."""
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        raise ValidationError(f"{text!r} is not a number") from None
    scaled = value * (10**decimals)
    if scaled != scaled.to_integral_value():
        raise ValidationError(f"{text!r} has more than {decimals} decimal places")
    return int(scaled)


def gwei_to_wei(value: str | int | float) -> int:
    return parse_units(str(value), 9)
