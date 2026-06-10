from django.http import HttpRequest
from fido2.server import Fido2Server
from fido2 import webauthn
from fido2.utils import websafe_decode


def _normalize_host(host: str) -> str:
    if host.startswith('[') and ']' in host:
        return host.split(']')[0].lstrip('[')
    if ':' in host:
        return host.split(':')[0]
    return host


def get_webauthn_server(request: HttpRequest) -> Fido2Server:
    rp_id = _normalize_host(request.get_host())
    rp = webauthn.PublicKeyCredentialRpEntity(name='BBAS Capstone', id=rp_id)
    return Fido2Server(rp, attestation='none')


def build_webauthn_user_entity(user) -> webauthn.PublicKeyCredentialUserEntity:
    return webauthn.PublicKeyCredentialUserEntity(
        id=user.username.encode('utf-8'),
        name=user.username,
        display_name=user.get_full_name() or user.username,
    )


def registered_credential_descriptors(user):
    descriptors = []
    for cred in user.webauthn_credentials.all():
        attested = webauthn.AttestedCredentialData(websafe_decode(cred.credential_data))
        descriptors.append(
            webauthn.PublicKeyCredentialDescriptor(
                type='public-key',
                id=attested.credential_id,
                transports=cred.transports or None,
            )
        )
    return descriptors


def build_registration_options(request):
    server = get_webauthn_server(request)
    user = build_webauthn_user_entity(request.user)
    descriptors = registered_credential_descriptors(request.user)
    return server.register_begin(
        user,
        credentials=descriptors or None,
        user_verification='required',
        authenticator_attachment='platform',
    )


def build_authentication_options(request, user):
    server = get_webauthn_server(request)
    descriptors = registered_credential_descriptors(user)
    return server.authenticate_begin(
        credentials=descriptors,
        user_verification='required',
    )
