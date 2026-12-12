// Synthetic forecast reports (no market data) shaped like GET /api/research/forecasts.
const m = (n: number, c80: number, c50: number, w80: number, w50: number) => ({
  n, intervals: { '0.8': { coverage: c80, width: w80 }, '0.5': { coverage: c50, width: w50 } },
})
export const linear = {
  file: 'syn-linear.json', config_hash: 'ab12', model_id: 'syn-linear', kind: 'linear', quantiles: [0.1, 0.25, 0.75, 0.9],
  pit_clean: true, label: null, disclaimer: 'x',
  horizons: [
    { horizon: 1, folds: [{ fold: 0, ...m(200, 0.72, 0.44, 0.031, 0.016) }, { fold: 1, ...m(200, 0.76, 0.47, 0.03, 0.015) }, { fold: 2, ...m(200, 0.7, 0.42, 0.032, 0.017) }], overall: m(600, 0.727, 0.443, 0.031, 0.016) },
    { horizon: 5, folds: [{ fold: 0, ...m(100, 0.74, 0.46, 0.07, 0.035) }], overall: m(100, 0.74, 0.46, 0.07, 0.035) },
  ],
  conformal: {
    method: 'cqr', calibration_fraction: 0.2,
    gate: { status: 'evaluated', gate_version: 1, results: { '1:0.8': true, '1:0.5': false } },
    coverage: [
      { horizon: 1, level: 0.8, nominal: 0.8, fold: null, n: 600, raw_coverage: 0.727, conformal_coverage: 0.795, band: [0.765, 0.835], in_band: true },
      { horizon: 1, level: 0.5, nominal: 0.5, fold: null, n: 600, raw_coverage: 0.443, conformal_coverage: 0.43, band: [0.46, 0.54], in_band: false },
      { horizon: 5, level: 0.8, nominal: 0.8, fold: null, n: 100, raw_coverage: 0.74, conformal_coverage: 0.8, band: [0.72, 0.88], in_band: true },
    ],
  },
}
export const chronos = {
  file: 'chronos-2.json', config_hash: 'cd34', model_id: 'chronos-2', kind: 'chronos-2', quantiles: [0.1, 0.25, 0.75, 0.9],
  pit_clean: false, label: 'contemporary pretrained, not PIT-clean', disclaimer: 'x', conformal: null,
  horizons: [{ horizon: 1, folds: [{ fold: 0, ...m(200, 0.8, 0.5, 0.028, 0.014) }], overall: m(600, 0.79, 0.49, 0.028, 0.014) }],
}
