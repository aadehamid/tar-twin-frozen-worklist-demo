"""A refused address is retryable. A failed sharing check is final."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import windows_native_smoke as smoke


@pytest.fixture
def launch(monkeypatch):
    events = []

    def simulate(refusals):
        def start(*args, stdout, **kwargs):
            assert "live" not in events
            process = Mock()
            if events.count("closed") < refusals:
                stdout.write(b"quick tunnel provisioning failed with status 429\n")
                events.append("closed")
                process.poll.return_value = 1
            else:
                stdout.write(b"https://temporary.trycloudflare.com")
                events.append("live")
                process.poll.return_value = None
                process.terminate.side_effect = lambda: events.remove("live")
                process.wait.side_effect = lambda **kw: events.append("closed")
            stdout.flush()
            return process

        provider = Mock(side_effect=start)
        monkeypatch.setattr(smoke.subprocess, "Popen", provider)
        return provider, events

    monkeypatch.setattr(smoke.time, "sleep", events.append)
    monkeypatch.setattr(smoke, "request", lambda *a, **kw: (200, "ready"))
    return simulate


def test_retry_only_before_a_url_is_issued(launch):
    provider, events = launch(2)
    with smoke.quick_tunnel("cloudflared", "http://localhost") as url:
        assert url == "https://temporary.trycloudflare.com" and "live" in events
    assert provider.call_count == 3 and events == ["closed", 30, "closed", 60, "closed"]


def test_operator_failure_stops_the_connection_and_the_job(launch):
    provider, events = launch(0)
    with pytest.raises(AssertionError, match="visitor"):
        with smoke.quick_tunnel("cloudflared", "http://localhost"):
            raise AssertionError("visitor got the book")
    assert provider.call_count == 1 and events == ["closed"]


def test_tunnel_stops_after_three_failures(launch):
    provider, events = launch(3)
    with pytest.raises(RuntimeError, match="429"):
        with smoke.quick_tunnel("cloudflared", "http://localhost"):
            pytest.fail("No public address was issued")
    assert provider.call_count == 3 and events == ["closed", 30, "closed", 60, "closed"]
