def pytest_configure(config) -> None:
    config.addinivalue_line(
        "markers",
        "e2e: infrastructure end-to-end checks; disabled unless an OMS5_E2E_* switch is set",
    )
    config.addinivalue_line("markers", "e2e_docker: opt-in OMS5 Docker E2E check")
    config.addinivalue_line("markers", "e2e_kind: opt-in OMS5 Kind E2E check")
    config.addinivalue_line("markers", "e2e_api_kind: opt-in public/ops API Kind check")
