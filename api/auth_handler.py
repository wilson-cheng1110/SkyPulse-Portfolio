"""
POST /api/auth
Local dev: returns a mock JWT token.
AWS: Cognito AdminInitiateAuth, returns real JWT tokens.
No Cognito authorizer on this route (it IS the auth route).
"""
import sys
import json
import time
import base64
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import USE_AWS


def _mock_jwt(username):
    """Generate a mock JWT for local development."""
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip('=')
    payload = base64.urlsafe_b64encode(json.dumps({
        "sub": username,
        "email": f"{username}@dev.local",
        "exp": int(time.time()) + 3600,
        "iss": "skypulse-local-dev",
    }).encode()).decode().rstrip('=')
    signature = base64.urlsafe_b64encode(b"dev-signature").decode().rstrip('=')
    return f"{header}.{payload}.{signature}"


def lambda_handler(event, context):
    body = json.loads(event.get('body', '{}'))
    username = body.get('username', '')
    password = body.get('password', '')

    # TODO: Restrict to S3 hosting domain for production
    if not username or not password:
        return {'statusCode': 400, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Missing credentials'})}

    if USE_AWS:
        import boto3
        import os
        cognito = boto3.client('cognito-idp')
        try:
            resp = cognito.admin_initiate_auth(
                UserPoolId=os.environ.get('COGNITO_POOL_ID', os.environ.get('COGNITO_USER_POOL_ID', '')),
                ClientId=os.environ.get('COGNITO_CLIENT_ID', ''),
                AuthFlow='ADMIN_USER_PASSWORD_AUTH',
                AuthParameters={
                    'USERNAME': username,
                    'PASSWORD': password,
                },
            )
            result = resp['AuthenticationResult']
            return {
                'statusCode': 200,
                'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({
                    'id_token': result['IdToken'],
                    'access_token': result['AccessToken'],
                    'refresh_token': result.get('RefreshToken', ''),
                    'expires_in': result['ExpiresIn'],
                })
            }
        except cognito.exceptions.NotAuthorizedException:
            return {'statusCode': 401, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Invalid credentials'})}
        except cognito.exceptions.UserNotFoundException:
            return {'statusCode': 401, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Invalid credentials'})}
        except Exception as e:
            return {'statusCode': 401, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Invalid credentials'})}
    else:
        # Local dev: accept any credentials
        token = _mock_jwt(username)
        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({
                'id_token': token,
                'access_token': token,
                'refresh_token': 'mock-refresh-token',
                'expires_in': 3600,
                'note': 'Local dev mode - any credentials accepted',
            })
        }
