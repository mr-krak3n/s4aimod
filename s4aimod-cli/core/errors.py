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
    "INTERNAL": ("internal", "Unexpected failure of the tool"),
    "USAGE": ("usage", "Wrong or incompatible arguments"),
    "BAD_VALUE": ("usage", "A value does not have the expected format or range"),
    "AMBIGUOUS": ("usage", "The selector matches several resources; details.candidates lists them"),
    "FILE_NOT_FOUND": ("not_found", "The file or folder does not exist"),
    "RESOURCE_NOT_FOUND": ("not_found", "No resource matches the selector"),
    "ITEM_NOT_FOUND": ("not_found", "The requested item inside the resource does not exist"),
    "BAD_FORMAT": ("format", "The content is invalid or corrupt"),
    "UNSUPPORTED": ("format", "Recognized but unsupported format or version"),
    "EXISTS": ("refused", "The destination already exists; use --force"),
    "NOT_A_WORKSPACE": ("not_found", "The workspace has not been created; create it with `workspace init`"),
    "PROTECTED_PATH": ("refused", "The path belongs to the game and is never modified"),
    "IO": ("external", "System error while reading or writing"),
    "TOOL_MISSING": ("external", "An external tool or optional dependency is missing"),
    "TOOL_FAILED": ("external", "An external tool returned an error"),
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
