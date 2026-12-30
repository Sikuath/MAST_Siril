import sys
from pathlib import Path
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor, as_completed

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from core.database import get_cached_search_by_target
from core.mast import get_products


TARGET = "M16"
MISSION = "JWST (James Webb Space Telescope)"
RADIUS = 0.15

# Petit échantillon d'observations déjà testées avec succès.
TEST_OBSIDS = [
    "89223612",
    "90712305",
    "90712437",
    "90746256",
]


def fetch_one(obsid):
    start = perf_counter()

    try:
        products = get_products(obsid)
        elapsed = perf_counter() - start

        return {
            "obsid": obsid,
            "elapsed": elapsed,
            "count": len(products),
            "error": None,
        }

    except Exception as exc:
        elapsed = perf_counter() - start

        return {
            "obsid": obsid,
            "elapsed": elapsed,
            "count": 0,
            "error": str(exc),
        }


def run_test(observations, workers):
    print(f"\n{'=' * 60}")
    print(f"TEST AVEC {workers} WORKER(S)")
    print(f"{'=' * 60}")

    start = perf_counter()
    results = []

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(fetch_one, obsid): obsid
            for obsid in observations
        }

        for future in as_completed(futures):
            result = future.result()
            results.append(result)

            if result["error"]:
                print(
                    f"{result['obsid']} : ÉCHEC "
                    f"({result['elapsed']:.2f}s) "
                    f"{result['error']}"
                )
            else:
                print(
                    f"{result['obsid']} : "
                    f"{result['elapsed']:.2f}s | "
                    f"{result['count']} produits"
                )

    total = perf_counter() - start
    successes = sum(r["error"] is None for r in results)

    print("-" * 60)
    print(f"Observations réussies : {successes}/{len(observations)}")
    print(f"Temps total           : {total:.2f}s")

    return total


def main():
    search = get_cached_search_by_target(
        TARGET, MISSION, RADIUS
    )

    if not search:
        print("Recherche M16/JWST introuvable.")
        return

    available = {
        str(obs["obsid"])
        for obs in search["observations"]
    }

    observations = [
        obsid for obsid in TEST_OBSIDS
        if obsid in available
    ]

    if not observations:
        print("Aucune observation de test disponible.")
        return

    print(f"Cible : {TARGET}")
    print(f"Observations testées : {len(observations)}")

    timings = {}

    timings[5] = run_test(observations, 5)

    print("\nCOMPARAISON")
    print("-" * 40)

    for workers, elapsed in timings.items():
        print(f"{workers} worker(s) : {elapsed:.2f}s")


if __name__ == "__main__":
    main()
