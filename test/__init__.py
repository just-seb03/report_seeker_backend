"""
Paquete de suites de pruebas unitarias, de contratos, errores, seguridad y carga
para Report Seeker Backend.

Ejecución completa:
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test

Ejecución por suite:
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_inputs
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_outputs
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_errors
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_permissions_and_security
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_load_and_stress
"""
