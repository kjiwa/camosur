"""Lists the text models Bedrock serves in us-west-2 with on-demand prices.

Usage: python scripts/models.py
Read-only. A model with no matching price row shows "-"; nothing is guessed.
"""

import sys

import boto3

from camosur.brain.evals.models import PRICING_REGION, REGION, catalogue, prices, render


def main() -> int:
    bedrock = boto3.client("bedrock", region_name=REGION)
    pricing = boto3.client("pricing", region_name=PRICING_REGION)
    print(render(catalogue(bedrock), prices(pricing)))
    print(
        "\nUSD per million tokens, on-demand standard; - means no matching price row."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
