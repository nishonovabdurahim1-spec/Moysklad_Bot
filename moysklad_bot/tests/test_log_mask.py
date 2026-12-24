"""Loglarga webhook secret va kalitlar yozilmasligi."""
import logging

import config
import log_mask


def test_mask_query_and_env_values(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cr3t-value-123")
    line = 'POST /ms-webhook?secret=s3cr3t-value-123&x=1 HTTP/1.1" 200'
    out = log_mask.mask(line)
    assert "s3cr3t" not in out and "secret=***&x=1" in out
    assert log_mask.mask("url https://x/y?token=abc") == "url https://x/y?token=***"
    assert "s3cr3t" not in log_mask.mask("raw s3cr3t-value-123 here")


def test_filter_rewrites_record(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cr3t-value-123")
    rec = logging.LogRecord("aiohttp.access", logging.INFO, "f", 1, '%s "%s"', ("1.2.3.4", "POST /ms-webhook?secret=s3cr3t-value-123"), None)
    log_mask.SecretFilter().filter(rec)
    assert rec.getMessage() == '1.2.3.4 "POST /ms-webhook?secret=***"'


def test_install_adds_filter_once():
    h = logging.StreamHandler()
    root = logging.getLogger()
    root.addHandler(h)
    try:
        log_mask.install()
        log_mask.install()
        assert sum(isinstance(f, log_mask.SecretFilter) for f in h.filters) == 1
    finally:
        root.removeHandler(h)
