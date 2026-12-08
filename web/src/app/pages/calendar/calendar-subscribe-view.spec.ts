import { feedUrl, googleSubscribeUrl, pushOutcome, webcalUrl } from './calendar-subscribe-view';

describe('calendar subscribe helpers', () => {
  it('builds the feed URL from the origin unless the server named one', () => {
    expect(feedUrl('/api/calendar-feed/t.ics', null, 'https://home.ts.net/')).toBe(
      'https://home.ts.net/api/calendar-feed/t.ics',
    );
    expect(feedUrl('/x.ics', 'https://pub.example/x.ics', 'https://o')).toBe(
      'https://pub.example/x.ics',
    );
  });

  it('turns the feed into webcal and a Google subscribe link', () => {
    expect(webcalUrl('https://h/f.ics')).toBe('webcal://h/f.ics');
    expect(googleSubscribeUrl('https://h/f.ics')).toBe(
      'https://calendar.google.com/calendar/r?cid=webcal%3A%2F%2Fh%2Ff.ics',
    );
  });

  it('says how the Google consent ended', () => {
    expect(pushOutcome('connected', null)).toContain('connected');
    expect(pushOutcome('failed', 'expired')).toContain('expired');
    expect(pushOutcome(null, null)).toBeNull();
  });
});
