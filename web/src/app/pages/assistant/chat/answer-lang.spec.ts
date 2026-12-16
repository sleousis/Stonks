import { answerLang, detectLang } from './answer-lang';

describe('detectLang (CHAT-A11Y-20)', () => {
  it('finds Greek from its script', () => {
    expect(detectLang('Το χαρτοφυλάκιο σου ανέβηκε 2% αυτή την εβδομάδα.')).toBe('el');
  });

  it('finds English from its common words', () => {
    expect(detectLang('Your portfolio is up 2% this week and the cash is in the paper book.')).toBe(
      'en',
    );
  });

  it('finds scripts that name one language', () => {
    expect(detectLang('ポートフォリオは今週2%上がりました。')).toBe('ja');
    expect(detectLang('포트폴리오가 이번 주에 2% 올랐습니다.')).toBe('ko');
    expect(detectLang('พอร์ตของคุณเพิ่มขึ้นสองเปอร์เซ็นต์')).toBe('th');
  });

  it('says nothing when it cannot tell', () => {
    expect(detectLang('')).toBeNull();
    expect(detectLang('AAPL.US 123.45')).toBeNull();
    // Latin script without English words: French, German, ... are not guessed.
    expect(detectLang('Votre portefeuille a gagné deux pour cent cette semaine.')).toBeNull();
    // Cyrillic is several languages.
    expect(detectLang('Ваш портфель вырос на два процента за неделю.')).toBeNull();
  });

  it('ignores code, links and figures when it counts', () => {
    const text = 'Η τιμή είναι `close > sma(20)` και [δες εδώ](https://example.com/a-b-c).';
    expect(detectLang(text)).toBe('el');
  });
});

describe('answerLang (CHAT-A11Y-20)', () => {
  it('marks only an answer in a language other than the console language', () => {
    const english = 'Your portfolio is up 2% this week and the cash is in the paper book.';
    expect(answerLang(english, 'en')).toBeNull();
    expect(answerLang(english, 'el')).toBe('en');
    expect(answerLang('Το χαρτοφυλάκιο σου ανέβηκε αυτή την εβδομάδα.', 'en')).toBe('el');
  });
});
