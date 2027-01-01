import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { FeaturesService } from '../../api/features.service';
import type { MeView } from '../../api/models';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { tick } from '../../../testing/http';
import { SessionService } from '../auth/session.service';
import { FeatureFlagsService } from './feature-flags.service';

describe('FeatureFlagsService', () => {
  const me = signal<MeView | null>(null);
  let assistant: ReturnType<typeof vi.fn>;
  let options: ReturnType<typeof vi.fn>;
  let intraday: ReturnType<typeof vi.fn>;
  let models: ReturnType<typeof vi.fn>;

  function create() {
    TestBed.configureTestingModule({
      providers: [
        {
          provide: SessionService,
          useValue: {
            me,
            isAdmin: () => me()?.role === 'admin',
            canRead: computed(() => !!me() && !me()?.password_change_due),
          },
        },
        { provide: FeaturesService, useValue: { assistant, options, intraday, models } },
      ],
    });
    return TestBed.inject(FeatureFlagsService);
  }

  beforeEach(() => {
    me.set(null);
    assistant = vi.fn().mockResolvedValue(false);
    options = vi.fn().mockResolvedValue(false);
    intraday = vi.fn().mockResolvedValue(false);
    models = vi.fn().mockResolvedValue(false);
  });

  it('counts a feature as on until the server says it is off (F42)', async () => {
    const flags = create();
    expect(flags.on('assistant')).toBe(true);
    TestBed.tick();
    expect(assistant).not.toHaveBeenCalled();
    me.set(TRADER);
    TestBed.tick();
    await tick();
    expect(assistant).toHaveBeenCalledTimes(1);
    expect(flags.on('assistant')).toBe(false);
    expect(flags.assistantOff()).toBe(true);
  });

  it('reads nothing while a first password waits to be replaced (REQ-ACCT-AUTH-12)', async () => {
    create();
    me.set({ ...TRADER, password_change_due: true });
    TestBed.tick();
    await tick();
    expect(assistant).not.toHaveBeenCalled();
    expect(options).not.toHaveBeenCalled();
    me.set(TRADER);
    TestBed.tick();
    await tick();
    expect(assistant).toHaveBeenCalledTimes(1);
  });

  it('asks nothing for a deputy, who may not read it (REQ-OPS-ABS-2)', async () => {
    create();
    me.set({ ...TRADER, role: 'deputy' });
    TestBed.tick();
    await tick();
    expect(assistant).not.toHaveBeenCalled();
    expect(options).not.toHaveBeenCalled();
  });

  it('keeps the feature when the status cannot be read', async () => {
    assistant.mockRejectedValue(new Error('offline'));
    const flags = create();
    me.set(TRADER);
    TestBed.tick();
    await tick();
    expect(flags.on('assistant')).toBe(true);
    expect(flags.assistantOff()).toBe(false);
  });

  it('turns options on only when option chains are stored', async () => {
    options.mockResolvedValue(true);
    const flags = create();
    me.set(TRADER);
    TestBed.tick();
    await tick();
    expect(flags.on('options')).toBe(true);
    // A trader never asks for the admin-only engine or model reads.
    expect(intraday).not.toHaveBeenCalled();
    expect(models).not.toHaveBeenCalled();
  });

  it('hides the engine and model versions from admins while they are off (AO-11)', async () => {
    const flags = create();
    me.set(ADMIN);
    TestBed.tick();
    await tick();
    expect(flags.on('options')).toBe(false);
    expect(flags.on('intraday')).toBe(false);
    expect(flags.on('models')).toBe(false);
  });

  it('shows the engine once a portfolio needs it and model versions once a fit waits', async () => {
    intraday.mockResolvedValue(true);
    models.mockResolvedValue(true);
    const flags = create();
    me.set(ADMIN);
    TestBed.tick();
    await tick();
    expect(flags.on('intraday')).toBe(true);
    expect(flags.on('models')).toBe(true);
  });
});
