// Test setup (angular.json "setupFiles"): the list of error codes is a lazy
// chunk in the app, loaded here once so a spec reads the words of each code.
import { loadErrorCodes } from '../app/core/http/error-codes';

await loadErrorCodes();
