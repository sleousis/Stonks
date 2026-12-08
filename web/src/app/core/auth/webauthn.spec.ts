import {
  creationOptions,
  credentialJson,
  fromB64url,
  passkeyErrorText,
  requestOptions,
  toB64url,
} from './webauthn';

describe('webauthn helpers', () => {
  it('round-trips base64url without padding', () => {
    const bytes = new Uint8Array([0, 251, 255, 62, 63, 1]);
    const text = toB64url(bytes)!;
    expect(text).not.toMatch(/[+/=]/);
    expect(new Uint8Array(fromB64url(text))).toEqual(bytes);
  });

  it('turns the server options into the browser shape', () => {
    const create = creationOptions({
      challenge: 'AAEC',
      rp: { id: 'stonks.test', name: 'Stonks' },
      user: { id: 'dXNy', name: 'ann', displayName: 'Ann' },
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
      excludeCredentials: [{ id: 'AQID', type: 'public-key', transports: ['internal'] }],
    });
    expect(new Uint8Array(create.challenge as ArrayBuffer)).toEqual(new Uint8Array([0, 1, 2]));
    expect(new TextDecoder().decode(create.user.id as ArrayBuffer)).toBe('usr');
    expect(new Uint8Array(create.excludeCredentials![0].id as ArrayBuffer)).toEqual(
      new Uint8Array([1, 2, 3]),
    );
    const get = requestOptions({ challenge: 'AAEC', rpId: 'stonks.test', allowCredentials: [] });
    expect(get.rpId).toBe('stonks.test');
    expect(get.allowCredentials).toEqual([]);
  });

  it('writes an assertion as JSON when the browser has no toJSON', () => {
    const buf = (n: number) => new Uint8Array([n]).buffer;
    const cred = {
      id: 'AQ',
      rawId: buf(1),
      type: 'public-key',
      authenticatorAttachment: 'platform',
      getClientExtensionResults: () => ({}),
      response: {
        clientDataJSON: buf(2),
        authenticatorData: buf(3),
        signature: buf(4),
        userHandle: buf(5),
      },
    } as unknown as PublicKeyCredential;
    expect(credentialJson(cred)).toEqual({
      id: 'AQ',
      rawId: 'AQ',
      type: 'public-key',
      authenticatorAttachment: 'platform',
      clientExtensionResults: {},
      response: {
        clientDataJSON: 'Ag',
        authenticatorData: 'Aw',
        signature: 'BA',
        userHandle: 'BQ',
      },
    });
  });

  it('names the browser refusals in plain words', () => {
    expect(passkeyErrorText({ name: 'NotAllowedError' })).toContain('closed or timed out');
    expect(passkeyErrorText({ name: 'InvalidStateError' })).toContain('already has a passkey');
    expect(passkeyErrorText(new Error('boom'))).toBeNull();
  });
});
