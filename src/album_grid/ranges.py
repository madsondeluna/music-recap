"""Conversao de --range / --from / --to em um intervalo de tempo concreto."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

PRESETS = ("7d", "1m", "3m", "6m", "12m", "all")

# Aceita Nd (dias), Nw (semanas), Nm (meses) e Ny (anos); os presets
# documentados sao um subconjunto, mas o parser e generico.
_RANGE_RE = re.compile(r"^(\d+)([dwmy])$")


class RangeError(ValueError):
    pass


@dataclass(frozen=True)
class TimeRange:
    # start None significa "desde sempre"; end e sempre definido.
    start: datetime | None
    end: datetime
    label: str

    @property
    def start_ts(self) -> int | None:
        return None if self.start is None else int(self.start.timestamp())

    @property
    def end_ts(self) -> int:
        return int(self.end.timestamp())


def _subtract_months(dt: datetime, months: int) -> datetime:
    # Subtracao de meses de calendario; o dia e ajustado ao fim do mes
    # quando necessario (31/03 menos 1 mes vira 28 ou 29/02).
    total = dt.year * 12 + (dt.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def _parse_day(value: str, flag: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise RangeError(f"{flag} must be YYYY-MM-DD, got {value!r}") from None


def _local(day: date, at: time) -> datetime:
    # Cada data recebe o offset do fuso local vigente naquele dia, e nao o
    # de hoje: 01/01 em Lyon e +01:00 mesmo quando o comando roda em julho.
    return datetime.combine(day, at).astimezone()


def parse_range(
    range_str: str | None,
    date_from: str | None,
    date_to: str | None,
    now: datetime | None = None,
) -> TimeRange:
    """Resolve os argumentos de periodo em um TimeRange com datas locais.

    --from/--to tem prioridade sobre --range. --to e inclusivo: cobre o
    dia inteiro ate 23:59:59 no fuso local.
    """
    now = (now or datetime.now()).astimezone()

    if date_from or date_to:
        if range_str:
            raise RangeError("use either --range or --from/--to, not both")
        start = None
        if date_from:
            start = _local(_parse_day(date_from, "--from"), time.min)
        end = now
        if date_to:
            end_day = _parse_day(date_to, "--to")
            end = min(now, _local(end_day, time(23, 59, 59)))
        if start is not None and start > end:
            raise RangeError("--from is after --to")
        label = f"{date_from or 'start'}_{date_to or now.date().isoformat()}"
        return TimeRange(start, end, label)

    range_str = (range_str or "7d").strip().lower()
    if range_str == "all":
        return TimeRange(None, now, "all")

    m = _RANGE_RE.match(range_str)
    if not m or int(m.group(1)) == 0:
        raise RangeError(
            f"invalid --range {range_str!r}; use one of {', '.join(PRESETS)} "
            "or --from/--to YYYY-MM-DD"
        )
    n, unit = int(m.group(1)), m.group(2)
    if unit == "d":
        start = now - timedelta(days=n)
    elif unit == "w":
        start = now - timedelta(weeks=n)
    elif unit == "m":
        start = _subtract_months(now, n)
    else:
        start = _subtract_months(now, 12 * n)
    return TimeRange(start, now, range_str)
