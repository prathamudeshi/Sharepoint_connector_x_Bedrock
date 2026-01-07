import requests
import sys

url = "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"

print(f"Testing connection to: {url}")
try:
    response = requests.get(url, timeout=10)
    print(f"Status Code: {response.status_code}")
    print("Success!")
except Exception as e:
    print(f"Error: {e}")
    import traceback
    traceback.print_exc()
