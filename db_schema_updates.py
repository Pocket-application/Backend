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
        # Credit cards: billing cycle, default rates, fees, and last 4 digits
        """
        ALTER TABLE cuentas
            ADD COLUMN IF NOT EXISTS dia_corte INT NULL CHECK (dia_corte BETWEEN 1 AND 31),
            ADD COLUMN IF NOT EXISTS dia_pago INT NULL CHECK (dia_pago BETWEEN 1 AND 31),
            ADD COLUMN IF NOT EXISTS tasa_mensual_default NUMERIC(8,4) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS tasa_ea_default NUMERIC(8,4) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS cuota_manejo_mensual NUMERIC(14,2) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS comision_avance_default NUMERIC(14,2) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS ultimos_digitos VARCHAR(4) NULL
        """,
        """
        CREATE TABLE IF NOT EXISTS tarjeta_planes_cuotas (
            id SERIAL PRIMARY KEY,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            cuenta_id INT NOT NULL REFERENCES cuentas(id) ON DELETE CASCADE,
            flujo_id INT NULL REFERENCES flujo(id) ON DELETE SET NULL,
            numero_autorizacion VARCHAR(32) NULL,
            descripcion TEXT NOT NULL,
            tipo_operacion VARCHAR(16) NOT NULL DEFAULT 'compra' CHECK (tipo_operacion IN ('compra', 'avance')),
            fecha_compra DATE NOT NULL,
            valor_original NUMERIC(14,2) NOT NULL CHECK (valor_original > 0),
            num_cuotas INT NOT NULL DEFAULT 1 CHECK (num_cuotas >= 1),
            cuota_actual INT NOT NULL DEFAULT 0 CHECK (cuota_actual >= 0),
            cuota_capital NUMERIC(14,2) NOT NULL CHECK (cuota_capital >= 0),
            saldo_pendiente NUMERIC(14,2) NOT NULL CHECK (saldo_pendiente >= 0),
            tasa_mensual NUMERIC(8,4) NOT NULL DEFAULT 0 CHECK (tasa_mensual >= 0),
            tasa_ea NUMERIC(8,4) NOT NULL DEFAULT 0 CHECK (tasa_ea >= 0),
            moneda_original VARCHAR(8) NULL,
            valor_moneda_original NUMERIC(14,2) NULL,
            activo BOOLEAN NOT NULL DEFAULT TRUE,
            notas TEXT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_tarjeta_planes_usuario_cuenta ON tarjeta_planes_cuotas(usuario_id, cuenta_id)",
        """
        CREATE TABLE IF NOT EXISTS tarjeta_cortes (
            id SERIAL PRIMARY KEY,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            cuenta_id INT NOT NULL REFERENCES cuentas(id) ON DELETE CASCADE,
            periodo_inicio DATE NOT NULL,
            periodo_fin DATE NOT NULL,
            fecha_limite_pago DATE NOT NULL,
            pago_minimo_calculado NUMERIC(14,2) NOT NULL DEFAULT 0,
            pago_total_calculado NUMERIC(14,2) NOT NULL DEFAULT 0,
            pago_minimo_manual NUMERIC(14,2) NULL,
            pago_total_manual NUMERIC(14,2) NULL,
            intereses_corrientes NUMERIC(14,2) NULL,
            intereses_mora NUMERIC(14,2) NOT NULL DEFAULT 0,
            otros_cargos NUMERIC(14,2) NULL,
            saldo_anterior NUMERIC(14,2) NOT NULL DEFAULT 0,
            pagos_abonos NUMERIC(14,2) NOT NULL DEFAULT 0,
            estado VARCHAR(20) NOT NULL DEFAULT 'proyectado' CHECK (estado IN ('proyectado', 'facturado', 'parcial', 'pagado')),
            monto_pagado NUMERIC(14,2) NOT NULL DEFAULT 0,
            fecha_pago_real DATE NULL,
            origen VARCHAR(24) NOT NULL DEFAULT 'manual' CHECK (origen IN ('calculado', 'manual', 'extracto_pdf')),
            notas TEXT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (cuenta_id, periodo_fin)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_tarjeta_cortes_usuario_cuenta ON tarjeta_cortes(usuario_id, cuenta_id)",
        """
        CREATE TABLE IF NOT EXISTS tarjeta_pagos_vinculados (
            id SERIAL PRIMARY KEY,
            usuario_id VARCHAR(9) NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            cuenta_id INT NOT NULL REFERENCES cuentas(id) ON DELETE CASCADE,
            corte_id INT NULL REFERENCES tarjeta_cortes(id) ON DELETE SET NULL,
            flujo_origen_id INT NOT NULL UNIQUE REFERENCES flujo(id) ON DELETE CASCADE,
            flujo_abono_id INT NULL REFERENCES flujo(id) ON DELETE SET NULL,
            plan_destino_id INT NULL REFERENCES tarjeta_planes_cuotas(id) ON DELETE SET NULL,
            fecha DATE NOT NULL,
            monto NUMERIC(14,2) NOT NULL CHECK (monto > 0),
            monto_a_minimo NUMERIC(14,2) NOT NULL DEFAULT 0,
            monto_a_capital NUMERIC(14,2) NOT NULL DEFAULT 0,
            notas TEXT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_tarjeta_pagos_usuario_cuenta ON tarjeta_pagos_vinculados(usuario_id, cuenta_id)",
        # Credit cards: full interest-rate table extracted from statements
        """
        ALTER TABLE cuentas
            ADD COLUMN IF NOT EXISTS tasas_interes_detalle JSONB NOT NULL DEFAULT '[]'::jsonb
        """,
    ]

    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
