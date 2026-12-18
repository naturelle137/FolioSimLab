// Synthetic withdrawal report shared by the report spec and the guide screenshots. It follows the
// identities of backend/src/foliosimlab/perf/withdrawals.py (gross = net + fees + taxes, totals are
// the sums of the years); fees are zero, so net is also gross minus tax.
type Money = Record<'gross' | 'net' | 'proceeds' | 'realised_gain' | 'tax_total', string>
type Values = Record<'start_value' | 'end_value' | 'rate', string | null>
const year = (y: number | null, v: Money & Values, taxes: Record<'kapest' | 'soli' | 'kist', string>) => ({
  year: y, fees: '0.00', taxes, ...v,
})

export const withdrawalReport = {
  portfolio_id: 'p', has_plan: true, flags: [],
  years: [
    year(2024, {
      gross: '4000.00', net: '3472.50', proceeds: '4000.00', realised_gain: '2000.00', tax_total: '527.50',
      start_value: '5000.00', end_value: '1600.00', rate: '0.6945',
    }, { kapest: '500.00', soli: '27.50', kist: '0.00' }),
    year(2025, {
      gross: '1000.00', net: '868.13', proceeds: '1000.00', realised_gain: '500.00', tax_total: '131.87',
      start_value: '1600.00', end_value: '700.00', rate: '0.5426',
    }, { kapest: '125.00', soli: '6.87', kist: '0.00' }),
  ],
  total: year(null, {
    gross: '5000.00', net: '4340.63', proceeds: '5000.00', realised_gain: '2500.00', tax_total: '659.37',
    start_value: null, end_value: '700.00', rate: null,
  }, { kapest: '625.00', soli: '34.37', kist: '0.00' }),
}
