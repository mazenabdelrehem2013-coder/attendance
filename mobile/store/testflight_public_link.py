"""Set up public TestFlight testing (an external beta group with a public link).

Runs in the Codemagic workflow ios-testflight-public, which provides the App Store Connect API key
as APP_STORE_CONNECT_ISSUER_ID / APP_STORE_CONNECT_KEY_IDENTIFIER / APP_STORE_CONNECT_PRIVATE_KEY.

    python3 store/testflight_public_link.py prepare <app id> <group name>
        Fills TestFlight's test information (feedback email, beta review contact and demo account,
        copied from the App Store version's App Review information) and makes sure the external
        group exists. Run before `app-store-connect publish --testflight --beta-group <group name>`.

    python3 store/testflight_public_link.py link <app id> <group name>
        Turns on the group's public link and prints it (also to testflight-link.txt).

It only reads the App Store version: it never changes or submits anything for App Store review.
"""
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from upload_screenshots import API, token  # noqa: E402  (same key handling)

PRIVACY_URL = 'https://raya.34.35.174.159.nip.io/privacy.html'
DESCRIPTION = (
    'Raya Attendance lets Raya employees check in and out at their workplace. '
    'Log in with the employee ID and password from HR, allow location while using the app, '
    'then tap Check in and Check out and look at My attendance.'
)
REVIEW_NOTES = (
    'Raya Attendance is the attendance app for Raya employees. The demo account is assigned to a '
    'workplace with GPS-only verification and a large radius, so check-in works from anywhere. '
    'Each new phone must be approved by HR; we approve the review phone promptly. Location is read '
    'only at the moment of check-in or check-out.'
)


def call(method, path, ok_missing=False, **kwargs):
    url = path if path.startswith('http') else API + path
    r = requests.request(method, url, headers={'Authorization': f'Bearer {token()}'}, timeout=60, **kwargs)
    if ok_missing and r.status_code == 404:
        return None
    if r.status_code >= 400:
        sys.exit(f'{method} {path} failed: {r.status_code} {r.text}')
    return r.json() if r.content else {}


def app_review_detail(app_id):
    """Contact and demo account from the newest App Store version's App Review information."""
    versions = call('GET', f'/apps/{app_id}/appStoreVersions', params={'filter[platform]': 'IOS', 'limit': 1})['data']
    if not versions:
        return {}
    detail = call('GET', f"/appStoreVersions/{versions[0]['id']}/appStoreReviewDetail", ok_missing=True)
    return (detail or {}).get('data', {}).get('attributes') or {}


def fill_beta_review_detail(app_id, source):
    detail = call('GET', f'/apps/{app_id}/betaAppReviewDetail')['data']
    current = detail['attributes']
    fields = ['contactFirstName', 'contactLastName', 'contactPhone', 'contactEmail',
              'demoAccountName', 'demoAccountPassword']
    changes = {f: source[f] for f in fields if not current.get(f) and source.get(f)}
    if source.get('demoAccountName') and not current.get('demoAccountName'):
        changes['demoAccountRequired'] = True
    if not current.get('notes'):
        changes['notes'] = REVIEW_NOTES
    if changes:
        call('PATCH', f"/betaAppReviewDetails/{detail['id']}", json={'data': {
            'type': 'betaAppReviewDetails', 'id': detail['id'], 'attributes': changes}})
    merged = {**current, **changes}
    missing = [f for f in ('contactFirstName', 'contactLastName', 'contactPhone', 'contactEmail') if not merged.get(f)]
    if missing:
        sys.exit(f'Beta review contact is missing {missing}: fill App Store Connect > TestFlight > Test Information.')
    print('Beta review contact and demo account:', 'updated' if changes else 'already filled',
          '| demo account set' if merged.get('demoAccountName') else '| no demo account')
    return merged


def fill_beta_localization(app_id, email):
    locs = call('GET', f'/apps/{app_id}/betaAppLocalizations')['data']
    wanted = {'feedbackEmail': email, 'description': DESCRIPTION, 'privacyPolicyUrl': PRIVACY_URL}
    if not locs:
        call('POST', '/betaAppLocalizations', json={'data': {
            'type': 'betaAppLocalizations',
            'attributes': {'locale': 'en-US', **wanted},
            'relationships': {'app': {'data': {'type': 'apps', 'id': app_id}}}}})
        print('TestFlight test information: created (en-US)')
        return
    for loc in locs:
        changes = {k: v for k, v in wanted.items() if not loc['attributes'].get(k)}
        if changes:
            call('PATCH', f"/betaAppLocalizations/{loc['id']}", json={'data': {
                'type': 'betaAppLocalizations', 'id': loc['id'], 'attributes': changes}})
        print(f"TestFlight test information ({loc['attributes']['locale']}):", 'updated' if changes else 'already filled')


def find_group(app_id, name):
    groups = call('GET', f'/apps/{app_id}/betaGroups', params={'limit': 200})['data']
    for g in groups:
        if g['attributes']['name'] == name:
            if g['attributes'].get('isInternalGroup'):
                sys.exit(f'"{name}" is an internal group; a public link needs an external group.')
            return g
    return None


def prepare(app_id, name):
    source = app_review_detail(app_id)
    merged = fill_beta_review_detail(app_id, source)
    fill_beta_localization(app_id, merged['contactEmail'])
    group = find_group(app_id, name)
    if not group:
        group = call('POST', '/betaGroups', json={'data': {
            'type': 'betaGroups',
            'attributes': {'name': name, 'feedbackEnabled': True},
            'relationships': {'app': {'data': {'type': 'apps', 'id': app_id}}}}})['data']
        print(f'Created external group "{name}"')
    else:
        print(f'External group "{name}" exists')


def link(app_id, name):
    group = find_group(app_id, name)
    if not group:
        sys.exit(f'No group "{name}"')
    if not group['attributes'].get('publicLinkEnabled'):
        group = call('PATCH', f"/betaGroups/{group['id']}", json={'data': {
            'type': 'betaGroups', 'id': group['id'],
            'attributes': {'publicLinkEnabled': True, 'publicLinkLimitEnabled': False}}})['data']
    url = group['attributes'].get('publicLink')
    if not url:
        sys.exit('Public link is on but Apple returned no URL yet; see App Store Connect > TestFlight.')
    print('=' * 60)
    print(f'PUBLIC TESTFLIGHT LINK: {url}')
    print('=' * 60)
    print('It accepts testers once Apple approves the build in Beta App Review (usually within a day).')
    with open('testflight-link.txt', 'w') as f:
        f.write(url + '\n')


if __name__ == '__main__':
    action, app_id, name = sys.argv[1], sys.argv[2], sys.argv[3]
    {'prepare': prepare, 'link': link}[action](app_id, name)
