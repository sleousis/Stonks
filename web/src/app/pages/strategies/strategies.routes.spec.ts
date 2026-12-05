import routes from './strategies.routes';

describe('strategies routes', () => {
  it('reads /strategies/models as Model versions, for admins, before a strategy id', () => {
    const paths = routes.map((r) => r.path);
    expect(paths.indexOf('models')).toBeGreaterThan(-1);
    expect(paths.indexOf('models')).toBeLessThan(paths.indexOf(':id'));
    const models = routes.find((r) => r.path === 'models')!;
    expect(models.title).toBe('Model versions');
    expect(models.canActivate?.length).toBe(1);
  });
});
