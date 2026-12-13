"""Create a dedicated application role from inside the private Azure network."""

import os

import psycopg
from psycopg import sql


def main() -> None:
    app_password = os.environ["DB_APP_PASSWORD"]
    with psycopg.connect(
        host=os.environ["DB_HOST"],
        dbname="netpulse",
        user="netpulse_admin",
        password=os.environ["DB_ADMIN_PASSWORD"],
        sslmode="verify-full",
        sslrootcert="/etc/ssl/certs/ca-certificates.crt",
        connect_timeout=10,
    ) as connection:
        role_exists = connection.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", ("netpulse_app",)
        ).fetchone()
        if role_exists is None:
            connection.execute("CREATE ROLE netpulse_app LOGIN")
        connection.execute(
            sql.SQL("ALTER ROLE netpulse_app PASSWORD {}").format(
                sql.Literal(app_password)
            )
        )
        connection.execute("GRANT CONNECT ON DATABASE netpulse TO netpulse_app")
        connection.execute("GRANT USAGE, CREATE ON SCHEMA public TO netpulse_app")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"Database provisioning failed ({type(exc).__name__}).") from None
