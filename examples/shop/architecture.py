from archetype import group, imports, rule
from archetype.rules import layers, no_cycles

with group("Layers"):
    @rule("layers-are-ordered")
    def layers_are_ordered() -> None:
        layers(
            [
                "shop.api",
                "shop.services",
                "shop.repositories",
                "shop.db",
            ]
        ).are_ordered()

    @rule("api-must-not-import-db")
    def api_must_not_import_db() -> None:
        imports("shop.api").must_not_import("shop.db")

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("shop")
