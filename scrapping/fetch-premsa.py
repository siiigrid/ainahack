
import os
import json
import getpass
import requests

APP_BASE_URL = "https://api.cvc.uab.es:8502/DAG/Arxiu44"
API_BASE_URL = f"{APP_BASE_URL}/api"

USERNAME = "testapi@cvc.uab.cat"


def get_access_token(username, password):
    """Authenticate and retrieve an access token."""

    login_url = f"{APP_BASE_URL}/api/login/access-token"

    response = requests.post(
        login_url,
        data={
            "username": username,
            "password": password
        },
        timeout=30
    )

    response.raise_for_status()

    token_data = response.json()
    access_token = token_data["access_token"]

    print("Successfully authenticated!")
    return access_token


# Ask for password without displaying it
password = getpass.getpass("API password: ")

# Authenticate
access_token = get_access_token(USERNAME, password)

# Authentication headers
HEADERS = {
    "Authorization": f"Bearer {access_token}"
}


# --------------------------------------------------
# 1. SEARCH IMAGES USING TEXT (FONS + REVISTA)
# --------------------------------------------------

def search_images_by_text(query, filters=None):

    params = {
        "query": query,
        "imageset_id": "public"
    }

    if filters:
        params["filters"] = json.dumps(filters)

    visual_response = requests.get(
        f"{API_BASE_URL}/search/",
        params=params,
        headers=HEADERS,
        timeout=60
    )

    caption_response = requests.get(
        f"{API_BASE_URL}/search-description/",
        params=params,
        headers=HEADERS,
        timeout=60
    )

    visual_response.raise_for_status()
    caption_response.raise_for_status()

    return {
        "visual": visual_response.json().get("results", []),
        "captions": caption_response.json().get("results", [])
    }


# --------------------------------------------------
# 2. SEARCH TEXT IN PREMSA
# --------------------------------------------------

def search_premsa_text(query, filters=None):

    params = {"query": query}

    if filters:
        params["filters"] = json.dumps(filters)

    response = requests.post(
        f"{API_BASE_URL}/text-search-press/",
        params=params,
        headers=HEADERS,
        timeout=60
    )

    response.raise_for_status()

    return response.json().get("results", [])


# --------------------------------------------------
# 3. SEARCH IMAGES USING AN UPLOADED IMAGE
# --------------------------------------------------

def search_by_image(image_path, filters=None):

    data = {}

    if filters:
        data["filters"] = json.dumps(filters)

    with open(image_path, "rb") as image_file:

        response = requests.post(
            f"{API_BASE_URL}/image-search/",
            files={
                "image": (
                    os.path.basename(image_path),
                    image_file
                )
            },
            data=data,
            headers=HEADERS,
            timeout=120
        )

    response.raise_for_status()

    return response.json().get("results", [])


# --------------------------------------------------
# EXAMPLES
# --------------------------------------------------

if __name__ == "__main__":

    # Search images by text
    results = search_images_by_text(
        "Una plaça de poble amb gent passejant"
    )

    print("\nVISUAL RESULTS:")
    print(json.dumps(results["visual"][:3], indent=2, ensure_ascii=False))

    print("\nCAPTION RESULTS:")
    print(json.dumps(results["captions"][:3], indent=2, ensure_ascii=False))

    # Search text in Premsa
    premsa = search_premsa_text(
        "La vida quotidiana a Barcelona durant els anys cinquanta"
    )

    print("\nPREMSA RESULTS:")
    print(json.dumps(premsa[:3], indent=2, ensure_ascii=False))

    # Search using an image
    # Uncomment to test:
    #
    # similar = search_by_image("fotografia.jpg")
    # print(json.dumps(similar[:3], indent=2, ensure_ascii=False))
