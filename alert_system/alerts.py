"""The example alerts of the demo. Each one is a different problem, so one is not taken as a repetition of another.

The fields are the ones that POST /api/v1/incidents/alert accepts.
"""
ALERTS = {
    "tls": {
        "title": "TLS certificate expired on the payments API",
        "severity": "P1",
        "service": "payments API",
        "source": "AWS",
        "description": "All client requests fail with x509: certificate has expired during the TLS handshake. "
                       "Internal health checks still pass. No deploy today.",
    },
    "dns": {
        "title": "DNS resolution failures across internal services",
        "severity": "P1",
        "service": "internal DNS",
        "source": "AWS",
        "description": "Services report SERVFAIL and timeouts resolving internal hostnames. Error rate grows in all "
                       "regions. A DNS configuration change was applied 20 minutes ago.",
    },
    "dbt": {
        "title": "DBT run failed and the orders tables are stale",
        "severity": "P2",
        "service": "data warehouse",
        "source": "DBT",
        "description": "The scheduled run failed on the orders model after a schema change in the source database. "
                       "Downstream dashboards show data from yesterday.",
    },
    "databricks": {
        "title": "Disk full on the job cluster",
        "severity": "P3",
        "service": "ingestion pipeline",
        "source": "Databricks",
        "description": "Executors fail with no space left on device. Ingestion jobs are retried and queues keep "
                       "growing since a debug log level was enabled.",
    },
    "airflow": {
        "title": "Airflow DAG daily_sales_load is failing",
        "severity": "P2",
        "service": "data orchestration",
        "source": "Airflow",
        "description": "The extract task times out connecting to the source database and all retries fail. The "
                       "downstream tasks did not run and the daily sales report is late.",
    },
}
