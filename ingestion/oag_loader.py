"""
OAG Loader (deprecated)
Originally planned for OAG historical pax data download.
Demand forecast now uses AviationStack + synthetic profiles
generated in Job 6. No OAG access required.
"""


def lambda_handler(event, context):
    return {'statusCode': 200, 'body': 'Deprecated — synthetic demand pipeline active'}
