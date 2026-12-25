import type { AttachmentLimits } from '../shell/models';

/** What the first bytes say a file is (spec 6.16). The server checks again. */
export type Sniffed = 'text' | 'image' | 'video' | 'pdf' | 'heic' | 'not_utf8' | 'refused';

/** Reason codes on a chip; each maps to a C-ATT row (see `reasonText`). */
export type RefusalCode =
  | 'too_large'
  | 'too_many'
  | 'video_too_long'
  | 'unsupported_type'
  | 'scan_unreadable'
  | 'pdf_locked'
  | 'bad_encoding'
  | 'heic_unsupported'
  | 'disk_low'
  | 'video_unreadable'
  | 'video_reload'
  | 'upload_failed';

export interface Refusal {
  code: RefusalCode;
}

/** Bytes to read before deciding. */
export const SNIFF_BYTES = 64;

function startsWith(b: Uint8Array, sig: readonly number[], at = 0): boolean {
  return sig.every((v, i) => b[at + i] === v);
}

function ascii(b: Uint8Array, from: number, to: number): string {
  return String.fromCharCode(...b.subarray(from, to));
}

/**
 * The kind from the first bytes. Image: PNG, JPEG, GIF, WebP. Video: ISO
 * base media (MP4, MOV) and Matroska/WebM; HEIC is ISO media too but its
 * brand says so. Text: valid UTF-8 with no NUL, and never markup the
 * browser could run (SVG, HTML, XML). Text that is not UTF-8 (Latin-1,
 * UTF-16) is `not_utf8`: the person is told to save it as UTF-8.
 */
export function sniff(head: Uint8Array): Sniffed {
  if (startsWith(head, [0x89, 0x50, 0x4e, 0x47])) return 'image';
  if (startsWith(head, [0xff, 0xd8, 0xff])) return 'image';
  if (ascii(head, 0, 4) === 'GIF8') return 'image';
  if (ascii(head, 0, 4) === 'RIFF' && ascii(head, 8, 12) === 'WEBP') return 'image';
  if (ascii(head, 0, 5) === '%PDF-') return 'pdf';
  if (ascii(head, 4, 8) === 'ftyp') {
    const brand = ascii(head, 8, 12);
    return /^(heic|heix|hevc|heim|heis|mif1|msf1)$/.test(brand) ? 'heic' : 'video';
  }
  if (startsWith(head, [0x1a, 0x45, 0xdf, 0xa3])) return 'video';
  // UTF-16 text (Excel's "Unicode text") starts with its byte order mark.
  if (startsWith(head, [0xff, 0xfe]) || startsWith(head, [0xfe, 0xff])) return 'not_utf8';
  if (head.includes(0)) return 'refused';
  let decoded: string;
  try {
    decoded = new TextDecoder('utf-8', { fatal: true }).decode(head);
  } catch {
    // A cut multi-byte character at the end of the sample is fine.
    try {
      decoded = new TextDecoder('utf-8', { fatal: true }).decode(head.subarray(0, head.length - 3));
    } catch {
      // Text in another encoding: named, never guessed (CHAT-ATT-17).
      return 'not_utf8';
    }
  }
  const start = decoded
    .replace(/^\uFEFF/, '')
    .trimStart()
    .toLowerCase();
  if (/^<(svg|!doctype html|html|\?xml)/.test(start)) return 'refused';
  return 'text';
}

/**
 * Client checks before an upload (CHAT-ATT-5, CHAT-ATT-9). The server enforces
 * the same. The only size cap is one file's bytes: no per-person total
 * (CHAT-SAFE-20). A PDF goes up and the server reads it as text (CHAT-ATT-18).
 */
export function checkFile(
  file: Pick<File, 'name' | 'size' | 'type'>,
  kind: Sniffed,
  alreadyInMessage: number,
  limits: AttachmentLimits,
): Refusal | null {
  if (alreadyInMessage >= limits.maxFiles) return { code: 'too_many' };
  if (kind === 'heic') return { code: 'heic_unsupported' };
  if (kind === 'refused') return { code: 'unsupported_type' };
  if (kind === 'not_utf8') return { code: 'bad_encoding' };
  // Video frames are what uploads, so a long clip's file size does not matter.
  if (kind !== 'video' && file.size > limits.maxFileBytes) return { code: 'too_large' };
  return null;
}

/** HEIC by name or type, for the picker before the bytes are read. */
export function looksHeic(file: Pick<File, 'name' | 'type'>): boolean {
  return /image\/hei[cf]/i.test(file.type) || /\.(heic|heif)$/i.test(file.name);
}

/** The `accept` list: iOS then hands over JPEG for photos (CHAT-ATT-13). */
export const ACCEPT =
  'image/jpeg,image/png,image/webp,image/gif,video/mp4,video/webm,video/quicktime,text/plain,text/csv,text/tab-separated-values,text/markdown,application/json,application/pdf,.txt,.md,.csv,.tsv,.json,.log,.pdf';
