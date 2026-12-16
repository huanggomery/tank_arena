import { describe, expect, it } from 'vitest';
import {
  FALLBACK_BOTS,
  addSeatToDraft,
  botModeError,
  buildMatchConfigPayload,
  createDefaultMatchForm,
  normalizeBotDescriptors,
} from './matchConfig';

describe('内置选手的模式限制', () => {
  it('服务端列表和离线列表保留相同的选手与模式', () => {
    expect(normalizeBotDescriptors(FALLBACK_BOTS)).toEqual(FALLBACK_BOTS);
    expect(normalizeBotDescriptors(null).map((bot) => bot.name)).toEqual([
      '新手', '高手', '星弧', '天顶',
    ]);
  });

  it.each([
    ['baseline_nova', '星弧'],
    ['baseline_zenith', '天顶'],
  ])('个人竞技中选中 %s 后报错，切换回大乱斗后可提交', (id, name) => {
    const draft = createDefaultMatchForm();
    draft.modeId = 'deathmatch';
    draft.seats[2].selection = `bot:${id}`;
    expect(botModeError(draft)).toContain(name);
    expect(() => buildMatchConfigPayload(draft)).toThrow('仅支持大乱斗');
    draft.modeId = 'free_for_all';
    expect(botModeError(draft)).toBeNull();
    expect(buildMatchConfigPayload(draft).participants[2]).toMatchObject({ bot_id: id, name });
  });

  it('切换个人竞技时列出所有冲突选手，换人后清除提示，自动补位只选可用选手', () => {
    const draft = createDefaultMatchForm();
    draft.seats[2].selection = 'bot:baseline_nova';
    draft.seats[3].selection = 'bot:baseline_zenith';
    draft.modeId = 'deathmatch';
    expect(botModeError(draft)).toContain('「星弧」、「天顶」');
    draft.seats[2].selection = 'bot:baseline_master';
    draft.seats[3].selection = 'bot:baseline_novice';
    for (let i = 0; i < 4; ++i) {
      draft.seats = addSeatToDraft(draft.seats, FALLBACK_BOTS, draft.modeId);
    }
    expect(botModeError(draft)).toBeNull();
    expect(buildMatchConfigPayload(draft).participants).toHaveLength(8);
  });
});
