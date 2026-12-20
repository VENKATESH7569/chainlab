"""Integer amounts in and out of human units, with no floats anywhere."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext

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


def parse_units(text: str, decimals: int, *, allow_negative: bool = False) -> int:
    """Parse a decimal string into the smallest unit, refusing excess precision.

    The arithmetic runs with enough digits for the input, so a large amount
    with many decimal places is scaled exactly instead of being rounded to
    Decimal's default 28 significant digits. Infinity, NaN and (unless asked
    for) negative amounts are refused.
    """
    raw = str(text).strip()
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValidationError(f"{text!r} is not a number") from None
    if not value.is_finite():
        raise ValidationError(f"{text!r} is not a finite amount")
    if value < 0 and not allow_negative:
        raise ValidationError(f"{text!r} is negative; amounts are zero or more")
    if decimals < 0:
        raise ValidationError(f"decimals must be zero or more, not {decimals}")
    digits = len(value.as_tuple().digits)
    exponent = int(value.as_tuple().exponent)  # finite, so an int
    if digits + max(exponent, 0) + decimals > 10_000:
        raise ValidationError(f"{text!r} is too large to be an amount")
    with localcontext() as context:
        context.prec = digits + abs(exponent) + decimals + 2
        scaled = value.scaleb(decimals)
        if scaled != scaled.to_integral_value():
            raise ValidationError(f"{text!r} has more than {decimals} decimal places")
        return int(scaled)


def gwei_to_wei(value: str | int | float) -> int:
    return parse_units(str(value), 9)
