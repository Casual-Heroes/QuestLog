"""Additive schema for Quest Control's per-instance mod manager."""

from sqlalchemy import text


DDL = (
    """
    CREATE TABLE IF NOT EXISTS quest_control_mod_packages (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        instance_name VARCHAR(64) NOT NULL,
        provider VARCHAR(32) NOT NULL,
        namespace VARCHAR(128) NOT NULL,
        package_name VARCHAR(128) NOT NULL,
        version_number VARCHAR(40) NOT NULL,
        installed_files_json MEDIUMTEXT NOT NULL,
        dependencies_json MEDIUMTEXT NOT NULL,
        is_dependency TINYINT(1) NOT NULL DEFAULT 0,
        installed_by_user_id INT NULL,
        installed_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_qc_mod_package (
            instance_name, provider, namespace, package_name
        ),
        KEY idx_qc_mod_instance (instance_name, provider, updated_at),
        KEY idx_qc_mod_dependency (instance_name, is_dependency)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS quest_control_mod_operations (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        instance_name VARCHAR(64) NOT NULL,
        provider VARCHAR(32) NOT NULL,
        action VARCHAR(20) NOT NULL,
        namespace VARCHAR(128) NOT NULL,
        package_name VARCHAR(128) NOT NULL,
        from_version VARCHAR(40) NULL,
        to_version VARCHAR(40) NULL,
        status VARCHAR(20) NOT NULL,
        details_json MEDIUMTEXT NULL,
        requested_by_user_id INT NULL,
        created_at BIGINT NOT NULL,
        completed_at BIGINT NULL,
        PRIMARY KEY (id),
        KEY idx_qc_mod_operation_instance (instance_name, created_at),
        KEY idx_qc_mod_operation_status (status, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS quest_control_mod_state (
        instance_name VARCHAR(64) NOT NULL,
        provider VARCHAR(32) NOT NULL,
        restart_required TINYINT(1) NOT NULL DEFAULT 0,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (instance_name, provider)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


TABLES = (
    "quest_control_mod_packages",
    "quest_control_mod_operations",
    "quest_control_mod_state",
)


def ensure_quest_control_mod_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))


def quest_control_mod_table_status(connection):
    rows = connection.execute(text(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN "
        "('quest_control_mod_packages','quest_control_mod_operations',"
        "'quest_control_mod_state')"
    )).fetchall()
    present = {row[0] for row in rows}
    return {name: name in present for name in TABLES}
