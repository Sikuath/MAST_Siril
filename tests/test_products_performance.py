import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from time import perf_counter

from core.database import (
    get_cached_search_by_target,
    get_observation_products,
    save_observation_products,
)
from core.mast import (
    get_products,
    prepare_science_image_product,
    roman_primary_product,
)


TARGET = "M16"
MISSION = "JWST (James Webb Space Telescope)"
RADIUS = 0.15


def run_test(pass_number, observations):
    totals = {
        "cache": 0.0,
        "mast": 0.0,
        "filter": 0.0,
        "save": 0.0,
    }

    cache_hits = 0
    mast_calls = 0
    product_count = 0

    print(f"\n{'=' * 65}")
    print(f"PASSAGE {pass_number}")
    print(f"{'=' * 65}")

    for obs in observations:
        obsid = str(obs["obsid"])

        start = perf_counter()
        cached = get_observation_products(obsid)
        elapsed = perf_counter() - start
        totals["cache"] += elapsed

        if cached is not None:
            cache_hits += 1
            product_count += len(cached)
            print(
                f"{obsid} : CACHE SQLite "
                f"({elapsed:.3f}s, {len(cached)} produit(s))"
            )
            continue

        print(f"{obsid} : cache absent ({elapsed:.3f}s)")

        start = perf_counter()

        try:
            roman_product = roman_primary_product(obs)

            if roman_product:
                products = [roman_product]
            else:
                products = get_products(obsid)
                mast_calls += 1

        except RuntimeError as exc:
            elapsed = perf_counter() - start
            totals["mast"] += elapsed
            print(
                f"{obsid} : ÉCHEC MAST après "
                f"{elapsed:.3f}s : {exc}"
            )
            continue

        elapsed = perf_counter() - start
        totals["mast"] += elapsed

        start = perf_counter()

        filtered = []

        for product in products:
            image_product = prepare_science_image_product(
                product, obs
            )

            if image_product is not None:
                filtered.append({
                    **image_product,
                    "_obsid": obsid,
                    "_mission": obs.get("obs_collection", "MAST"),
                    "_filters": obs.get("filters", ""),
                })

        elapsed = perf_counter() - start
        totals["filter"] += elapsed

        start = perf_counter()
        save_observation_products(obsid, filtered)
        elapsed = perf_counter() - start
        totals["save"] += elapsed

        product_count += len(filtered)

        print(
            f"{obsid} : MAST {totals['mast']:.3f}s cumulés | "
            f"{len(products)} brut(s) | "
            f"{len(filtered)} scientifique(s)"
        )

    print(f"\nBILAN PASSAGE {pass_number}")
    print("-" * 65)
    print(f"Observations             : {len(observations)}")
    print(f"Cache SQLite utilisé     : {cache_hits}")
    print(f"Appels MAST              : {mast_calls}")
    print(f"Produits scientifiques  : {product_count}")
    print(f"Lecture SQLite           : {totals['cache']:.3f}s")
    print(f"Récupération MAST        : {totals['mast']:.3f}s")
    print(f"Filtrage scientifique   : {totals['filter']:.3f}s")
    print(f"Sauvegarde SQLite       : {totals['save']:.3f}s")
    print(
        f"TOTAL                   : "
        f"{sum(totals.values()):.3f}s"
    )


def main():
    search = get_cached_search_by_target(
        TARGET,
        MISSION,
        RADIUS,
    )

    if not search:
        print("Recherche M16 / JWST introuvable dans SQLite.")
        return

    observations = search["observations"]

    print(f"Cible : {TARGET}")
    print(f"Mission : {MISSION}")
    print(f"Observations : {len(observations)}")

    run_test(1, observations)
    run_test(2, observations)


if __name__ == "__main__":
    main()
