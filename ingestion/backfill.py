"""
Backfill (deprecated)
Originally planned for Eurocontrol R&D dataset download.
Training data is now generated synthetically from AAPA/Cirium-calibrated
delay profiles in Job 1 + Job 2. No external dataset required.
"""


def lambda_handler(event, context):
    return {'statusCode': 200, 'body': 'Deprecated — synthetic data pipeline active'}
