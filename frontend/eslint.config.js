import js from '@eslint/js'
import intlify from '@intlify/eslint-plugin-vue-i18n'
import globals from 'globals'
import pluginVue from 'eslint-plugin-vue'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  { ignores: ['dist/**', 'node_modules/**', 'playwright-report/**', 'test-results/**'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  ...pluginVue.configs['flat/recommended'],
  ...intlify.configs['flat/recommended'],
  {
    files: ['**/*.vue'],
    languageOptions: { parserOptions: { parser: tseslint.parser } },
  },
  {
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    settings: { 'vue-i18n': { localeDir: './src/locales/*.json', messageSyntaxVersion: '^11.0.0' } },
    rules: {
      '@intlify/vue-i18n/no-raw-text': 'error',
      '@intlify/vue-i18n/no-missing-keys': 'error',
      // en.json is prepared but may be empty until v0.9.0.
      '@intlify/vue-i18n/no-missing-keys-in-other-files': 'off',
    },
  },
  {
    // E2E screenshots go through e2e/screenshot.ts, so that a gate run leaves docs/ untouched.
    files: ['e2e/**/*.ts'],
    rules: {
      'no-restricted-syntax': [
        'error',
        ...[
          'Literal[value=/(^|\\u002F)docs(\\u002F|$)/]',
          'TemplateElement[value.raw=/(^|\\u002F)docs(\\u002F|$)/]',
          "CallExpression[callee.property.name='screenshot'] Property[key.name='path'][value.callee.name!='shotPath']",
        ].map((selector) => ({ selector, message: 'Use shotPath() from e2e/screenshot.ts; specs never write to docs/.' })),
      ],
    },
  },
  {
    // Specs take `test` from e2e/test.ts, which fails a test that leaves an `/api` request unanswered.
    files: ['e2e/**/*.spec.ts', 'e2e/**/*.case.ts'],
    rules: {
      'no-restricted-imports': [
        'error',
        { paths: [{ name: '@playwright/test', importNames: ['test'], message: "Import test from e2e/test.ts." }] },
      ],
    },
  },
)
