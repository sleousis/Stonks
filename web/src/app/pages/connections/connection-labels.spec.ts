import {
  fieldLabel,
  fieldNoun,
  providerFlow,
  offersPaper,
  providerGives,
  providerName,
  providerReach,
} from './connection-labels';
import { ALPACA, SNAPTRADE } from './connections.fixtures';

describe('connection labels', () => {
  it('names key fields in plain words', () => {
    expect(fieldLabel('api_key')).toBe('API key');
    expect(fieldLabel('secret_key')).toBe('Secret key');
    expect(fieldLabel('client_id')).toBe('Client ID');
    expect(fieldLabel('user-secret')).toBe('User secret');
  });

  it('writes a field name for a sentence, keeping API', () => {
    expect(fieldNoun('api_key')).toBe('API key');
    expect(fieldNoun('secret_key')).toBe('secret key');
  });

  it('says a gateway provider runs through the server, not keys', () => {
    expect(providerFlow({ ...ALPACA, needs_gateway: true })).toBe(
      'Runs through an IB Gateway on the server. Pick the gateway your admin set up.',
    );
  });

  it('calls the CSV connection CSV imports', () => {
    expect(providerName([ALPACA], 'csv')).toBe('CSV imports');
  });

  it('says what a provider reads, in a fixed order', () => {
    expect(providerGives(ALPACA)).toBe('Reads positions, cash and activity.');
    expect(providerGives({ ...ALPACA, capabilities: ['read_balances'] })).toBe('Reads cash.');
    expect(providerGives({ ...ALPACA, capabilities: [] })).toBe('Reads your account.');
  });

  it('says whether a broker only reads or also trades when allowed (F53)', () => {
    expect(providerReach(ALPACA)).toBe('Reads, and places orders when you allow it.');
    expect(providerReach(SNAPTRADE)).toBe('Reads only. It never places an order there.');
    // REQ-LEAD-BRK-5: a broker that could trade but has not passed the checks says why
    expect(
      providerReach({
        ...ALPACA,
        can_trade: false,
        read_only_reason: 'Stonks has no broker checks for this route yet, so it only reads.',
      }),
    ).toBe('Reads only for now. Stonks has no broker checks for this route yet, so it only reads.');
  });

  it('offers a paper switch only for key brokers that can trade', () => {
    expect(offersPaper(ALPACA)).toBe(true);
    expect(offersPaper(SNAPTRADE)).toBe(false);
  });

  it('falls back to the short name when the provider list is missing', () => {
    expect(providerName([ALPACA], 'alpaca')).toBe('Alpaca');
    expect(providerName(undefined, 'alpaca')).toBe('alpaca');
  });
});
