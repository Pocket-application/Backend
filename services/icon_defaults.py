import unicodedata

POCKET_COLOR_PALETTE: tuple[str, ...] = (
    "#10B981",
    "#0EA5E9",
    "#6366F1",
    "#F43F5E",
    "#F59E0B",
    "#A855F7",
    "#14B8A6",
    "#F97316",
    "#3B82F6",
    "#EC4899",
    "#84CC16",
    "#EAB308",
    "#059669",
    "#8B5CF6",
    "#EF4444",
    "#06B6D4",
    "#D946EF",
    "#0F766E",
    "#2563EB",
    "#EA580C",
    "#22C55E",
    "#C026D3",
    "#DC2626",
    "#4F46E5",
    "#D97706",
    "#E11D48",
    "#64748B",
    "#BE123C",
    "#475569",
    "#78716C",
)


def _normalize(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.strip().lower())
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def default_category_color(index: int) -> str:
    return POCKET_COLOR_PALETTE[index % len(POCKET_COLOR_PALETTE)]


_ACCOUNT_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("cdt", "deposito", "boveda", "caja fuerte"), "vault"),
    (("prestamo", "deuda", "credito personal"), "hand-coins"),
    (("por cobrar", "cobrar", "factura", "recibo"), "receipt"),
    (("cripto", "crypto", "bitcoin", "btc", "eth", "gema", "oro", "patrimonio"), "gem"),
    (("billetera digital", "nequi", "daviplata", "dale", "movii"), "smartphone"),
    (("ahorro", "emergencia", "reserva", "alcancia", "meta"), "piggy-bank"),
    (("alimento", "comida", "mercado", "super"), "utensils"),
    (("bancolombia", "davivienda", "bbva", "banco", "scotiabank", "bogota", "occidente", "popular", "av villas", "itau", "banistmo"), "landmark"),
    (("billetera", "efectivo", "cash", "cartera"), "wallet"),
    (("bolsillo", "cajita", "colchon", "pocket"), "coins"),
    (("casa", "vivienda", "hogar", "arriendo", "apto", "apartamento"), "home"),
    (("cesant", "seguro", "pension", "proteccion", "porvenir", "fondo"), "shield-check"),
    (("dato", "movil", "celular", "app"), "smartphone"),
    (("internet", "wifi", "fibra", "claro", "tigo", "movistar"), "wifi"),
    (("moto", "carro", "auto", "vehiculo", "transporte"), "car"),
    (("nomina", "salario", "sueldo", "quincena", "vales", "sodexo", "bono"), "banknote"),
    (("tarjeta", "credito", "visa", "mastercard", "amex", "nu", "nubank", "rappi"), "credit-card"),
    (("proyecto", "negocio", "empresa", "freelance", "trabajo"), "briefcase"),
    (("servicio", "energia", "luz", "agua", "gas", "acueducto"), "zap"),
    (("inversion", "accion", "bolsa", "etf"), "trending-up"),
    (("dolar", "usd", "divisa", "euro"), "dollar-sign"),
    (("moneda",), "coins"),
    (("entidad", "cooperativa"), "building-2"),
)

_ACCOUNT_TYPE_FALLBACK = {
    "efectivo": "wallet",
    "banco": "landmark",
    "billetera_digital": "smartphone",
    "tarjeta_credito": "credit-card",
    "prestamo": "hand-coins",
    "ahorro": "piggy-bank",
    "inversion": "trending-up",
    "cdt": "vault",
    "cripto": "gem",
    "pension_cesantias": "shield-check",
    "bolsillo": "coins",
    "por_cobrar": "receipt",
    "vales": "banknote",
}


def infer_account_icon(nombre: str, tipo: str = "banco") -> str:
    norm = _normalize(nombre)
    for keywords, icon in _ACCOUNT_RULES:
        if any(k in norm for k in keywords):
            return icon
    return _ACCOUNT_TYPE_FALLBACK.get(tipo, "wallet")


_CATEGORY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("aliment", "comida", "mercado", "restaurante", "super", "almuerzo", "cena", "desayuno"), "utensils"),
    (("cafe", "coffee", "panaderia", "snack"), "coffee"),
    (("gasolina", "combustible", "fuel", "tanqueo"), "fuel"),
    (("transporte", "bus", "metro", "pasaje", "transmilenio", "mio"), "bus"),
    (("carro", "auto", "moto", "taxi", "uber", "didi", "vehiculo", "parqueadero", "peaje"), "car"),
    (("vivienda", "arriendo", "alquiler", "hipoteca", "casa", "apartamento", "administracion"), "home"),
    (("internet", "wifi", "fibra"), "wifi"),
    (("telefono", "celular", "datos", "plan movil"), "phone"),
    (("servicio", "energia", "luz", "agua", "gas", "aseo", "acueducto"), "zap"),
    (("medico", "doctor", "consulta", "odontolog", "clinica"), "stethoscope"),
    (("salud", "farmacia", "medicina", "drogueria", "eps", "hospital"), "heart-pulse"),
    (("educacion", "universidad", "colegio", "curso", "clase", "matricula", "unir"), "graduation-cap"),
    (("libro", "lectura", "papeleria"), "book-open"),
    (("ropa", "calzado", "zapatos", "vestuario", "moda"), "shirt"),
    (("compra", "venta", "tienda", "amazon", "ecommerce", "shopping"), "shopping-bag"),
    (("entretenimiento", "ocio", "cine", "juego", "salida", "streaming", "netflix", "disney"), "film"),
    (("musica", "spotify", "concierto"), "music"),
    (("viaje", "vuelo", "hotel", "vacacion", "tiquete", "turismo"), "plane"),
    (("mascota", "perro", "gato", "veterinari"), "paw-print"),
    (("tecnologia", "software", "laptop", "comput", "claude", "openai", "hosting", "dominio", "app"), "laptop"),
    (("deporte", "gym", "gimnasio", "fitness", "entrenamiento"), "dumbbell"),
    (("donacion", "regalo", "obsequio", "caridad", "diezmo", "ofrenda"), "gift"),
    (("factura", "recibo"), "receipt"),
    (("obligacion", "financiera", "impuesto", "cuota", "banco", "tarjeta", "deuda"), "landmark"),
    (("prestamo", "reembolso", "devolucion"), "hand-coins"),
    (("suscripcion", "membresia", "recurrente"), "repeat"),
    (("salario", "sueldo", "nomina", "quincena"), "banknote"),
    (("honorario", "trabajo", "consultoria", "freelance", "proyecto"), "briefcase"),
    (("comision",), "percent"),
    (("bonificacion", "bono", "prima", "premio"), "award"),
    (("interes", "rendimiento"), "coins"),
    (("dividendo", "inversion", "accion"), "trending-up"),
    (("extraordinario", "otros ingresos", "suerte"), "sparkles"),
    (("transferencia",), "repeat"),
)


def infer_category_icon(nombre: str, tipo_movimiento: str = "Egreso") -> str:
    norm = _normalize(nombre)
    for keywords, icon in _CATEGORY_RULES:
        if any(k in norm for k in keywords):
            return icon
    return "briefcase" if tipo_movimiento == "Ingreso" else "tag"
