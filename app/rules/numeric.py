from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re

def decimal_places(v):
    """Decimal places in a source numeric lexeme, including recorded zeroes."""
    v = Decimal(v)
    if not v.is_finite(): raise ValueError('Non-finite decimal')
    return max(0, -v.as_tuple().exponent)

def report_cell_format(cell):
    """Read the cell's Excel number format, rather than XML padding zeroes.

    Percent formats keep the stored fraction for calculation (2 displayed
    decimals require 4 fraction decimals). General uses significant decimals.
    """
    if cell.get('kind') != 'n' or cell.get('value') is None: return None
    try:
        value=Decimal(cell['value']); places=decimal_places(value)
    except (ValueError, InvalidOperation): return None
    if not value: places=0
    else:
        for digit in reversed(value.as_tuple().digits):
            if digit or not places: break
            places-=1
    fmt=cell.get('number_format','General')
    sections=fmt.split(';')
    section=sections[1] if value<0 and len(sections)>1 else sections[2] if not value and len(sections)>2 else sections[0]
    section=re.sub(r'\[[^\]]*\]|"[^"]*"|\\.|_.|\*.', '', section).strip().replace('(','').replace(')','').replace('-','').replace('+','')
    match=re.fullmatch(r'[#0?,]+(?:\.([#0?]+))?(%)?',section)
    percent=bool(match and match.group(2))
    if match:
        fraction=match.group(1) or ''
        display_places=max(fraction.count('0'),min(max(0,places-(2 if percent else 0)),len(fraction)))
        places=display_places+(2 if percent else 0)
    else: display_places=places
    return dict(places=places,display_places=display_places,percent=percent,number_format=fmt)

def report_cell_precision(cell):
    info=report_cell_format(cell)
    return info['places'] if info is not None else None

def rounded(v, places):
    with localcontext() as ctx:
        ctx.prec = 65
        return Decimal(v).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)

def exact_db(v, precision=65, scale=25):
    """Reject loss of precision before MySQL DECIMAL insertion."""
    v = Decimal(v)
    if not v.is_finite(): raise ValueError('Non-finite decimal')
    with localcontext() as ctx:
        ctx.prec = max(precision + scale, len(v.as_tuple().digits) + scale)
        if v != v.quantize(Decimal(1).scaleb(-scale)) or abs(v) >= Decimal(10) ** (precision - scale):
            raise ValueError(f'DECIMAL({precision},{scale}) cannot represent value exactly')
    return v
