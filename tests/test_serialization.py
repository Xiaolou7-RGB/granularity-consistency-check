from decimal import Decimal
from app.api import dump
from app.storage.models import Result

def test_decimal_api_preserves_tail_as_text():
    r=Result(difference=Decimal('-96.71400000000000000000001'))
    assert dump(r)['difference']=='-96.71400000000000000000001'
