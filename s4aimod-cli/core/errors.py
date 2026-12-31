"""Errors with a stable code. Each code belongs to a class with its exit code."""

EXIT = {
    "ok": 0,
    "internal": 1,
    "usage": 2,
    "not_found": 3,
    "format": 4,
    "refused": 5,
    "external": 6,
}

# code -> (exit class, explanation)
CODES = {
    "INTERNAL": ("internal", "Fallo no previsto de la herramienta"),
    "USAGE": ("usage", "Argumentos incorrectos o incompatibles"),
    "BAD_VALUE": ("usage", "Un valor no tiene el formato o rango esperado"),
    "AMBIGUOUS": ("usage", "El selector coincide con varios recursos; details.candidates los lista"),
    "FILE_NOT_FOUND": ("not_found", "El fichero o carpeta no existe"),
    "RESOURCE_NOT_FOUND": ("not_found", "Ningún recurso coincide con el selector"),
    "ITEM_NOT_FOUND": ("not_found", "El elemento pedido dentro del recurso no existe"),
    "BAD_FORMAT": ("format", "El contenido no es válido o está dañado"),
    "UNSUPPORTED": ("format", "Formato o versión reconocidos pero no soportados"),
    "EXISTS": ("refused", "El destino ya existe; usa --force"),
    "NOT_A_WORKSPACE": ("not_found", "El workspace no está creado; créalo con `workspace init`"),
    "PROTECTED_PATH": ("refused", "La ruta pertenece al juego y nunca se modifica"),
    "IO": ("external", "Error del sistema al leer o escribir"),
    "TOOL_MISSING": ("external", "Falta una herramienta externa o dependencia opcional"),
    "TOOL_FAILED": ("external", "Una herramienta externa devolvió un error"),
}


class S4Error(Exception):
    def __init__(self, code, message, **details):
        assert code in CODES, code
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    @property
    def exit_code(self):
        return EXIT[CODES[self.code][0]]

    def as_dict(self):
        d = {"code": self.code, "message": self.message}
        if self.details:
            d["details"] = self.details
        return d
