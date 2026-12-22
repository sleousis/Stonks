// @ts-check
const eslint = require('@eslint/js');
const { defineConfig } = require('eslint/config');
const tseslint = require('typescript-eslint');
const angular = require('angular-eslint');

module.exports = defineConfig([
  {
    // Generated from openapi.json by `npm run api:generate`; never hand-edited.
    ignores: ['src/app/api/generated/**', 'dist/**', '.angular/**'],
  },
  {
    files: ['**/*.ts'],
    extends: [
      eslint.configs.recommended,
      tseslint.configs.recommended,
      tseslint.configs.stylistic,
      angular.configs.tsRecommended,
    ],
    processor: angular.processInlineTemplates,
    rules: {
      '@angular-eslint/directive-selector': [
        'error',
        { type: 'attribute', prefix: 'app', style: 'camelCase' },
      ],
      '@angular-eslint/component-selector': [
        'error',
        { type: 'element', prefix: 'app', style: 'kebab-case' },
      ],
      '@angular-eslint/prefer-on-push-component-change-detection': 'error',
      '@angular-eslint/prefer-signals': 'error',
      'no-console': ['error', { allow: ['error'] }],
    },
  },
  {
    // Components and pages go through the domain services in src/app/api/,
    // never through the generated client directly.
    files: ['src/app/**/*.ts'],
    ignores: ['src/app/api/**'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              regex: 'api/generated(/(sdk|client).*)?$',
              message: 'Use a domain service from src/app/api/ instead of the generated client.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
  {
    // Every time goes through core/format, in the person's zone
    // (REQ-QUAL-I18N-3): never the browser's clock or one fixed zone.
    files: ['src/app/**/*.ts'],
    ignores: ['src/app/api/generated/**', 'src/app/**/*.spec.ts', 'src/app/**/testing.ts'],
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector:
            'MemberExpression[property.name=/^(getHours|getMinutes|toLocaleTimeString|toTimeString)$/]',
          message: "Use core/format (formatTime, formatDateTime): it shows the person's time zone.",
        },
        {
          selector: "Literal[value='Europe/Berlin']",
          message: 'Use personZone() from core/format: each person has their own time zone.',
        },
      ],
    },
  },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
    rules: {
      '@angular-eslint/template/prefer-control-flow': 'error',
    },
  },
]);
