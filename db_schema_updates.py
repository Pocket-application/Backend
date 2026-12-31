from sqlalchemy import Engine, text


def ensure_pocket_schema(engine: Engine, schema: str = "finanzas") -> None:
    """Applies idempotent DDL extensions required by Pocket phases 1-6."""
    statements = [
        f"SET search_path TO {schema}",
        # Phase 1: session metadata on refresh_tokens
        """
        ALTER TABLE refresh_tokens
            ADD COLUMN IF NOT EXISTS user_agent TEXT,
            ADD COLUMN IF NOT EXISTS ip_address TEXT,
            ADD COLUMN IF NOT EXISTS last_used_at TIMESTAMPTZ NOT NULL DEFAULT now()
        """,
        # Phase 1: password reset tokens (hashed SHA-256 only)
        """
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id SERIAL PRIMARY KEY,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_password_reset_usuario ON password_reset_tokens(usuario_id)",
        # Phase 2: richer account metadata
        """
        ALTER TABLE cuentas
            ADD COLUMN IF NOT EXISTS tipo VARCHAR(32) NOT NULL DEFAULT 'banco',
            ADD COLUMN IF NOT EXISTS cupo_credito NUMERIC(14,2) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS color VARCHAR(32) NOT NULL DEFAULT '#10B981',
            ADD COLUMN IF NOT EXISTS icono VARCHAR(40) NOT NULL DEFAULT 'wallet',
            ADD COLUMN IF NOT EXISTS institucion TEXT,
            ADD COLUMN IF NOT EXISTS activa BOOLEAN NOT NULL DEFAULT TRUE
        """,
        # Phase 3: categories hierarchy and monthly budgets
        """
        ALTER TABLE categorias
            ADD COLUMN IF NOT EXISTS parent_id INT NULL REFERENCES categorias(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS presupuesto_mensual NUMERIC(14,2) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS color VARCHAR(32) NOT NULL DEFAULT '#10B981',
            ADD COLUMN IF NOT EXISTS icono VARCHAR(40) NOT NULL DEFAULT 'tag'
        """,
        # Phase 4: optional transfer fee
        """
        ALTER TABLE transferencias
            ADD COLUMN IF NOT EXISTS comision NUMERIC(14,2) NOT NULL DEFAULT 0
        """,
        # Store time (HH:MM) on movements; existing historical rows default to noon (12:00:00)
        """
        ALTER TABLE flujo
            ADD COLUMN IF NOT EXISTS hora TIME NOT NULL DEFAULT '12:00:00'
        """,
        # Phase 5: scheduled payments / commitments & executions
        """
        CREATE TABLE IF NOT EXISTS compromisos (
            id SERIAL PRIMARY KEY,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            titulo TEXT NOT NULL,
            monto NUMERIC(14,2) NOT NULL CHECK (monto > 0),
            tipo_movimiento tipo_movimiento_enum NOT NULL DEFAULT 'Egreso',
            cuenta_id INT NOT NULL REFERENCES cuentas(id) ON DELETE RESTRICT,
            categoria_id INT NOT NULL REFERENCES categorias(id) ON DELETE RESTRICT,
            frecuencia VARCHAR(20) NOT NULL DEFAULT 'unico',
            fecha_inicio DATE NOT NULL,
            fecha_fin DATE NULL,
            activo BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_compromisos_usuario ON compromisos(usuario_id)",
        """
        CREATE TABLE IF NOT EXISTS compromiso_ejecuciones (
            id SERIAL PRIMARY KEY,
            compromiso_id INT NOT NULL REFERENCES compromisos(id) ON DELETE CASCADE,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            fecha_programada DATE NOT NULL,
            flujo_id INT NULL REFERENCES flujo(id) ON DELETE SET NULL,
            pagado_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (compromiso_id, fecha_programada)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_compromiso_ejec_usuario ON compromiso_ejecuciones(usuario_id)",
        # Phase 6: user preferences
        """
        CREATE TABLE IF NOT EXISTS usuario_preferencias (
            usuario_id VARCHAR(9) PRIMARY KEY REFERENCES usuarios(id) ON DELETE CASCADE,
            moneda VARCHAR(8) NOT NULL DEFAULT 'COP',
            formato_numerico VARCHAR(16) NOT NULL DEFAULT 'es-CO',
            dia_corte INT NOT NULL DEFAULT 1 CHECK (dia_corte BETWEEN 1 AND 31),
            idioma VARCHAR(8) NOT NULL DEFAULT 'es',
            zona_horaria VARCHAR(64) NOT NULL DEFAULT 'America/Bogota',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        """
        ALTER TABLE usuario_preferencias
            ADD COLUMN IF NOT EXISTS zona_horaria VARCHAR(64) NOT NULL DEFAULT 'America/Bogota'
        """,
    ]

    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
