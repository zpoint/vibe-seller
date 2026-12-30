"""A presigned upload URL never reaches the server log whole."""

import logging

import pytest

from app.url_redact import RedactUrlFilter

pytestmark = pytest.mark.unit


def _line(url: str) -> str:
    record = logging.LogRecord(
        'httpx',
        logging.INFO,
        __file__,
        1,
        'HTTP Request: %s %s',
        ('PUT', url),
        None,
    )
    RedactUrlFilter().filter(record)
    return record.getMessage()


def test_a_path_token_is_masked():
    line = _line('https://ads.example/stand-in/reports/blob/AbC123tokenXYZ987')
    assert 'AbC123tokenXYZ987' not in line
    assert '/stand-in/reports/blob/****' in line


def test_a_query_signature_is_masked_and_ids_in_paths_stay():
    line = _line(
        'https://bucket.example/uploads/f-1.csv?Signature=abc&Expires=9'
    )
    assert 'abc' not in line
    task = 'https://h/api/tasks/0a817a8b-1d92-4aaa-a9d7-974e4ee3c3a0/x'
    assert '0a817a8b-1d92-4aaa-a9d7-974e4ee3c3a0' in _line(task)
