import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest import mock

import pytest
import requests
import uncurl

import httpybench


def make_context(url="http://test.local/"):
    return SimpleNamespace(url=url, method="get", cookies={}, headers={}, data=None, verify=True)


def full_result(name, response_time=0.1):
    return {
        "Thread Name": name,
        "Average response time": response_time,
        "Median response time": response_time,
        "Fastest response time": response_time,
        "Slowest response time": response_time,
        "Successful responses": 1,
        "Success rate": 1.0,
        "Response times": [response_time],
    }


@pytest.fixture(autouse=True)
def clear_result_queue():
    while not httpybench.RESULT_QUEUE.empty():
        httpybench.RESULT_QUEUE.get_nowait()


def test_worker_success():
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.return_value = mock.Mock(ok=True, status_code=200)
        httpybench.benchmark_worker(make_context(), 3, 0, 30)

    result = httpybench.RESULT_QUEUE.get_nowait()
    assert result["Successful responses"] == 3
    assert result["Success rate"] == 1.0
    assert len(result["Response times"]) == 3
    assert "Average response time" in result
    assert result["95th percentile"] == max(result["Response times"])
    assert result["99th percentile"] == max(result["Response times"])


def test_worker_all_requests_fail():
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.side_effect = requests.exceptions.ConnectionError("refused")
        httpybench.benchmark_worker(make_context(), 2, 0, 30)

    result = httpybench.RESULT_QUEUE.get_nowait()
    assert result["Successful responses"] == 0
    assert result["Success rate"] == 0.0
    assert result["Response times"] == []
    assert "Average response time" not in result


def test_worker_non_2xx_counts_as_failure():
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.return_value = mock.Mock(ok=False, status_code=500)
        httpybench.benchmark_worker(make_context(), 1, 0, 30)

    result = httpybench.RESULT_QUEUE.get_nowait()
    assert result["Successful responses"] == 0
    assert result["Success rate"] == 0.0
    assert "Response time" in result


def test_worker_passes_timeout_to_request():
    context = make_context()
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.return_value = mock.Mock(ok=True, status_code=200)
        httpybench.benchmark_worker(context, 1, 0, 7)

    session_cls.return_value.request.assert_called_once_with(
        "get", context.url, cookies={}, headers={}, json=None, timeout=7, proxies=None, verify=True)


def test_worker_passes_verify_to_request():
    context = make_context()
    context.verify = False
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.return_value = mock.Mock(ok=True, status_code=200)
        httpybench.benchmark_worker(context, 1, 0, 30)

    session_cls.return_value.request.assert_called_once_with(
        "get", context.url, cookies={}, headers={}, json=None, timeout=30, proxies=None, verify=False)


def test_worker_passes_proxies_to_request():
    context = make_context()
    proxies = {"http": "http://localhost:9999", "https": "http://localhost:9999"}
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.return_value = mock.Mock(ok=True, status_code=200)
        httpybench.benchmark_worker(context, 1, 0, 30, proxies)

    session_cls.return_value.request.assert_called_once_with(
        "get", context.url, cookies={}, headers={}, json=None, timeout=30, proxies=proxies, verify=True)


def test_build_proxies_adds_default_scheme():
    assert httpybench.build_proxies("localhost:9999") == {
        "http": "http://localhost:9999", "https": "http://localhost:9999"}
    assert httpybench.build_proxies("socks5://localhost:1080") == {
        "http": "socks5://localhost:1080", "https": "socks5://localhost:1080"}
    assert httpybench.build_proxies(None) is None


def test_worker_hints_once_on_ssl_error(capsys):
    with mock.patch("httpybench.r.Session") as session_cls:
        session_cls.return_value.request.side_effect = requests.exceptions.SSLError(
            "unable to get local issuer certificate")
        httpybench.benchmark_worker(make_context(), 2, 0, 30)

    out = capsys.readouterr().out
    assert out.count("--insecure") == 1


def test_cookie_flag_parsed_as_cookies_not_body():
    curl = "curl 'http://test.local/' -X 'POST' -b 'a=1; b=2' -H 'Accept: */*'"
    context = uncurl.parse_context(httpybench.rewrite_cookie_flag(curl))

    assert context.data is None
    assert dict(context.cookies) == {"a": "1", "b": "2"}
    assert context.method == "post"


def test_print_results_with_mixed_success_and_failure(capsys):
    httpybench.RESULT_QUEUE.put(full_result("Worker thread 0"))
    httpybench.RESULT_QUEUE.put({
        "Thread Name": "Worker thread 1",
        "Successful responses": 0,
        "Success rate": 0.0,
        "Response times": [],
    })

    httpybench.print_results(timedelta(seconds=1))

    out = capsys.readouterr().out
    assert "Worker thread 0" in out
    assert "Worker thread 1" in out
    assert "Average results" in out


def test_save_results_creates_and_appends(tmp_path):
    savefile = tmp_path / "results.json"
    benchmark_info = {"Time": datetime.now(), "Requests": 1}
    httpybench.RESULT_QUEUE.put(full_result("Worker thread 0"))

    httpybench.save_results(benchmark_info, str(savefile))
    assert len(json.loads(savefile.read_text())) == 1

    httpybench.save_results(benchmark_info, str(savefile))
    assert len(json.loads(savefile.read_text())) == 2


def test_end_to_end_against_local_server(tmp_path, capsys):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    curl_file = tmp_path / "curl.txt"
    curl_file.write_text(f'curl "http://127.0.0.1:{port}/"')

    try:
        with curl_file.open() as f:
            httpybench.main(file=f, requests=2, threads=1, thread_creation_delay=0,
                            request_delay=0, timeout=5, savefile=None, proxy=None, insecure=False)
    finally:
        server.shutdown()

    out = capsys.readouterr().out
    assert "Worker thread 0" in out
    assert "100.00%" in out
