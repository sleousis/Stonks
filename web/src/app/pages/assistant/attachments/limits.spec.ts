import { DEFAULT_LIMITS } from '../shell/models';
import { checkFile, sniff } from './limits';

const bytes = (...b: number[]) => new Uint8Array(b);
const text = (s: string) => new TextEncoder().encode(s);

describe('sniff', () => {
  it('CHAT-ATT-9: reads the first bytes, not the file name', () => {
    expect(sniff(bytes(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a))).toBe('image');
    expect(sniff(bytes(0xff, 0xd8, 0xff, 0xe0))).toBe('image');
    expect(sniff(text('GIF89a'))).toBe('image');
    expect(sniff(text('RIFF\0\0\0\0WEBP'))).toBe('image');
    expect(sniff(text('%PDF-1.7'))).toBe('pdf');
    expect(sniff(text('<svg xmlns="x">'))).toBe('refused');
    expect(sniff(text('  <!DOCTYPE html><p>'))).toBe('refused');
    expect(sniff(text('ticker,close\nAAPL.US,1'))).toBe('text');
    expect(sniff(bytes(0x00, 0x01, 0x02))).toBe('refused');
    expect(sniff(text('\0\0\0 ftypheic'))).toBe('heic');
    expect(sniff(text('\0\0\0 ftypisom'))).toBe('video');
    expect(sniff(bytes(0x1a, 0x45, 0xdf, 0xa3))).toBe('video');
  });
});

describe('checkFile', () => {
  const file = (name: string, size: number, type = '') =>
    ({ name, size, type }) as Pick<File, 'name' | 'size' | 'type'>;

  it('CHAT-ATT-9: a file over 20 MB is refused with its size on the chip', () => {
    expect(checkFile(file('a.png', 21 * 1024 * 1024), 'image', 0, DEFAULT_LIMITS)).toEqual({
      code: 'too_large',
    });
  });

  it('CHAT-ATT-9: the sixth file of a message is refused', () => {
    expect(checkFile(file('a.txt', 10), 'text', 5, DEFAULT_LIMITS)).toEqual({ code: 'too_many' });
  });

  it('CHAT-ATT-18: a PDF uploads; the server reads it as text', () => {
    expect(checkFile(file('a.pdf', 10), 'pdf', 0, DEFAULT_LIMITS)).toBe(null);
  });

  it('CHAT-SAFE-20: the only cap is 50 MB per file', () => {
    expect(DEFAULT_LIMITS.maxFileBytes).toBe(50 * 1024 * 1024);
    expect(checkFile(file('a.pdf', 50 * 1024 * 1024 + 1), 'pdf', 0, DEFAULT_LIMITS)).toEqual({
      code: 'too_large',
    });
  });

  it('CHAT-ATT-13: HEIC is refused unless the browser converted it', () => {
    expect(checkFile(file('a.heic', 10), 'heic', 0, DEFAULT_LIMITS)).toEqual({
      code: 'heic_unsupported',
    });
  });

  it('CHAT-ATT-6: SVG, HTML and binary files are refused as the wrong type', () => {
    expect(checkFile(file('a.svg', 10), 'refused', 0, DEFAULT_LIMITS)).toEqual({
      code: 'unsupported_type',
    });
  });

  it('CHAT-SAFE-20: no per-person total: many files in a row all pass', () => {
    for (let i = 0; i < 50; i++) {
      expect(checkFile(file('a.txt', 40 * 1024 * 1024), 'text', 0, DEFAULT_LIMITS)).toBe(null);
    }
  });

  it('accepts a small text file', () => {
    expect(checkFile(file('a.csv', 10), 'text', 0, DEFAULT_LIMITS)).toBe(null);
  });
});
