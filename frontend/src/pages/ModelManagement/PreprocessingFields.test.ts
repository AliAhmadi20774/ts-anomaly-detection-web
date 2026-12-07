import { describe, expect, it } from 'vitest';
import { buildPreprocessing } from './PreprocessingFields';

describe('preprocessing form payload', () => {
  it('retains training order and maps the fitted coefficients to the API fields', () => {
    const recipe = buildPreprocessing([
      { kind: 'resample', method: 'mean' },
      { kind: 'standardize', mean: '-2, 1.5', scale: '0.125, 2e-1' },
      { kind: 'window', size: 48, tail: 'reject' },
      { kind: 'minmax', scale: '1, 0.5', offset: '-1, 0', lower: -1, upper: 1, clip: true },
    ], 2);
    expect(recipe).toEqual([
      { type: 'resample', method: 'mean' },
      { type: 'normalize', method: 'standardize', mean: [-2, 1.5], scale: [0.125, 0.2] },
      { type: 'window', size: 48, tail: 'reject' },
      { type: 'normalize', method: 'minmax', scale: [1, 0.5], offset: [-1, 0], range: [-1, 1], clip: true },
    ]);
  });

  it('rejects resampling after a window or a recipe without a window', () => {
    expect(() => buildPreprocessing([{ kind: 'resample', method: 'max' }], 1)).toThrow('exactly one windowing step');
    expect(() => buildPreprocessing([
      { kind: 'window', size: 48, tail: 'drop' }, { kind: 'resample', method: 'max' },
    ], 1)).toThrow('Move resampling before windowing');
  });

  it('rejects empty coefficients instead of treating them as zero', () => {
    expect(() => buildPreprocessing([
      { kind: 'standardize', mean: '1, ', scale: '0.5, 1' },
      { kind: 'window', size: 48, tail: 'drop' },
    ], 2)).toThrow('mean must contain 2 finite values');
  });
});
