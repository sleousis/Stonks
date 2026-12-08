import { InjectionToken } from '@angular/core';

import { t } from '../i18n/translate';

/**
 * The browser half of a passkey ceremony (WebAuthn). The server sends the
 * options as JSON with binary fields in base64url; this turns them into the
 * `navigator.credentials` shape, asks the phone or security key, and turns
 * the answer back into JSON (what `PublicKeyCredential.toJSON()` gives).
 *
 * Behind the `PASSKEYS` token so tests can swap in a fake authenticator.
 */
export interface Passkeys {
  /** This browser can make and use passkeys (a secure page with WebAuthn). */
  supported(): boolean;
  create(options: Record<string, unknown>): Promise<Record<string, unknown>>;
  get(options: Record<string, unknown>): Promise<Record<string, unknown>>;
}

export const PASSKEYS = new InjectionToken<Passkeys>('PASSKEYS', {
  providedIn: 'root',
  factory: () => browserPasskeys,
});

export function fromB64url(text: string): ArrayBuffer {
  const b64 = text.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

export function toB64url(
  buf: ArrayBuffer | ArrayBufferView | null | undefined,
): string | undefined {
  if (!buf) return undefined;
  const bytes =
    buf instanceof ArrayBuffer
      ? new Uint8Array(buf)
      : new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

type Json = Record<string, unknown>;
interface Descriptor {
  id: string;
  type: string;
  transports?: string[];
}

function descriptors(list: unknown): PublicKeyCredentialDescriptor[] | undefined {
  if (!Array.isArray(list)) return undefined;
  return (list as Descriptor[]).map((d) => ({
    ...d,
    type: 'public-key',
    id: fromB64url(d.id),
    transports: d.transports as AuthenticatorTransport[] | undefined,
  }));
}

/** Server JSON to `PublicKeyCredentialCreationOptions`. */
export function creationOptions(json: Json): PublicKeyCredentialCreationOptions {
  const user = json['user'] as Json;
  return {
    ...(json as object),
    challenge: fromB64url(json['challenge'] as string),
    user: { ...(user as object), id: fromB64url(user['id'] as string) },
    excludeCredentials: descriptors(json['excludeCredentials']),
  } as PublicKeyCredentialCreationOptions;
}

/** Server JSON to `PublicKeyCredentialRequestOptions`. */
export function requestOptions(json: Json): PublicKeyCredentialRequestOptions {
  return {
    ...(json as object),
    challenge: fromB64url(json['challenge'] as string),
    allowCredentials: descriptors(json['allowCredentials']),
  } as PublicKeyCredentialRequestOptions;
}

/** A credential to the JSON the server reads (`toJSON()` where the browser has it). */
export function credentialJson(cred: PublicKeyCredential): Json {
  const native = (cred as unknown as { toJSON?: () => Json }).toJSON;
  if (typeof native === 'function') return native.call(cred);
  const r = cred.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  const response: Json = { clientDataJSON: toB64url(r.clientDataJSON) };
  if ('attestationObject' in r && r.attestationObject) {
    response['attestationObject'] = toB64url(r.attestationObject);
    response['transports'] = typeof r.getTransports === 'function' ? r.getTransports() : [];
  } else {
    response['authenticatorData'] = toB64url(r.authenticatorData);
    response['signature'] = toB64url(r.signature);
    response['userHandle'] = toB64url(r.userHandle);
  }
  return {
    id: cred.id,
    rawId: toB64url(cred.rawId),
    type: cred.type,
    authenticatorAttachment: cred.authenticatorAttachment ?? undefined,
    clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
    response,
  };
}

const browserPasskeys: Passkeys = {
  supported: () =>
    typeof window !== 'undefined' &&
    window.isSecureContext &&
    typeof window.PublicKeyCredential === 'function' &&
    !!navigator.credentials,
  async create(options) {
    const cred = await navigator.credentials.create({ publicKey: creationOptions(options) });
    if (!cred) throw new Error(t('No passkey was made.'));
    return credentialJson(cred as PublicKeyCredential);
  },
  async get(options) {
    const cred = await navigator.credentials.get({ publicKey: requestOptions(options) });
    if (!cred) throw new Error(t('No passkey was used.'));
    return credentialJson(cred as PublicKeyCredential);
  },
};

/**
 * A plain sentence for a browser's refusal. The person cancelling the
 * prompt (or it timing out) reads as a choice, not a fault.
 */
export function passkeyErrorText(err: unknown): string | null {
  const name = (err as { name?: string } | null)?.name;
  if (name === 'NotAllowedError' || name === 'AbortError') {
    return t('The passkey prompt was closed or timed out. Try again, or use a code.');
  }
  if (name === 'InvalidStateError') return t('This device already has a passkey for your account.');
  if (name === 'SecurityError') {
    return t('Passkeys need the Stonks address itself over https. Use a code here.');
  }
  return null;
}
