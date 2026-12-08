"""Kayıt modelleri: veritabanı sütun sınırlarını aşan değerler kayıt oluşturulurken yakalanmalı."""

import pytest
from pydantic import ValidationError

from corpreg.records import MAX_REG_NUMBER, CompanyRecord, FinancialRecord


def _company(**kw):
    return CompanyRecord(**{"country": "XX", "registration_number": "1", "source_name": "test", **kw})


@pytest.mark.parametrize("field, value", [
    ("registration_number", "9" * (MAX_REG_NUMBER + 1)),  # record_id "XX:" + kayıt no en fazla 64
    ("tax_id", "9" * 65),
    ("activity_code", "A" * 33),
    ("activity_scheme", "S" * 17),
])
def test_too_long_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        _company(**{field: value})


def test_limits_apply_after_trimming_spaces():
    assert _company(activity_code="  " + "A" * 32 + "  ").activity_code == "A" * 32
    assert len(_company(registration_number="9" * MAX_REG_NUMBER).record_id) == 64


def test_out_of_range_numbers_are_rejected():
    with pytest.raises(ValidationError):
        FinancialRecord(year=2024, employees=10**12)
    with pytest.raises(ValidationError):
        FinancialRecord(year=2024, currency="DINAR")
