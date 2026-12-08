// Test setup (angular.json "setupFiles"): the Greek catalogue is a lazy
// chunk in the app, loaded here once so a spec can switch to Greek and read
// the Greek text at once.
import { loadGreek } from '../app/core/i18n/translate';

await loadGreek();
