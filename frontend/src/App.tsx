import { useCallback, useEffect, useRef, useState } from 'react';
import {
  controlMatch,
  createMatch,
  deleteReplay,
  fetchBots,
  fetchGameConfig,
  fetchModes,
  fetchPowerups,
  fetchReplays,
} from './api/arenaApi';
import { ArenaCanvas } from './components/ArenaCanvas';
import { BottomBar } from './components/BottomBar';
import { GlobalSettingsModal } from './components/GlobalSettingsModal';
import { HomeView } from './components/HomeView';
import { KeybindingsModal } from './components/KeybindingsModal';
import { MatchSummaryModal } from './components/MatchSummaryModal';
import { ModeSetupView } from './components/ModeSetupView';
import { ReplayListView } from './components/ReplayListView';
import { ReplayPlayerView } from './components/ReplayPlayerView';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import { useArenaSocket } from './hooks/useArenaSocket';
import type {
  BotDescriptor,
  GameModeId,
  GlobalSettings,
  KeyBindingsMap,
  MapSize,
  ReplayListItem,
} from './types/arena';
import { loadGlobalSettings, saveGlobalSettings } from './utils/globalSettings';
import {
  computePlayerInput,
  isBoundGameplayCode,
  loadKeyBindings,
  saveKeyBindings,
} from './utils/keybindings';
import {
  FALLBACK_BOTS,
  type MatchFormDraft,
  buildMatchConfigPayload,
  createDefaultMatchForm,
} from './utils/matchConfig';

type AppScreen = 'home' | 'setup' | 'game' | 'replays' | 'replay_player';

export function App() {
  const [screen, setScreen] = useState<AppScreen>('home');
  const [bots, setBots] = useState<BotDescriptor[]>(FALLBACK_BOTS);
  const [draft, setDraft] = useState<MatchFormDraft>(() =>
    createDefaultMatchForm(FALLBACK_BOTS),
  );
  const [keyBindings, setKeyBindings] = useState<KeyBindingsMap>(() => loadKeyBindings());
  const [globalSettings, setGlobalSettings] = useState<GlobalSettings>(() =>
    loadGlobalSettings(),
  );
  const [activeModal, setActiveModal] = useState<'none' | 'settings' | 'keys'>('none');
  const [summaryDismissed, setSummaryDismissed] = useState(false);

  // Live match state
  const [matchId, setMatchId] = useState<string | null>(null);
  const [wsUrl, setWsUrl] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [setupError, setSetupError] = useState<string | null>(null);

  // Replays state
  const [replays, setReplays] = useState<ReplayListItem[]>([]);
  const [replaysLoading, setReplaysLoading] = useState(false);
  const [replaysError, setReplaysError] = useState<string | null>(null);
  const [activeReplayId, setActiveReplayId] = useState<string | null>(null);

  const socket = useArenaSocket(screen === 'game' ? wsUrl : null);
  const pressedRef = useRef<Set<string>>(new Set());
  const lastInputRef = useRef<{ p1: string; p2: string }>({ p1: '', p2: '' });

  const refreshReplays = useCallback(async (signal?: AbortSignal) => {
    setReplaysLoading(true);
    setReplaysError(null);
    try {
      const list = await fetchReplays(signal);
      setReplays(list);
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return;
      setReplaysError(err instanceof Error ? err.message : '加载回放列表失败');
    } finally {
      setReplaysLoading(false);
    }
  }, []);

  // Load metadata, bots, config & replays on mount
  useEffect(() => {
    const ctrl = new AbortController();
    Promise.allSettled([
      fetchModes(ctrl.signal),
      fetchPowerups(ctrl.signal),
      fetchBots(ctrl.signal),
      fetchGameConfig(ctrl.signal),
    ]).then((results) => {
      const botRes = results[2];
      const cfgRes = results[3];
      const loadedBots =
        botRes.status === 'fulfilled' && botRes.value.length > 0 ? botRes.value : null;
      const loadedCfg = cfgRes.status === 'fulfilled' ? cfgRes.value : null;
      if (loadedBots) {
        setBots(loadedBots);
      }
      if (loadedBots || loadedCfg) {
        setDraft((prev) => ({
          ...createDefaultMatchForm(loadedBots ?? bots, loadedCfg),
          modeId: prev.modeId,
        }));
      }
    });
    void refreshReplays(ctrl.signal);
    return () => ctrl.abort();
  }, [refreshReplays]);

  // Persist custom keybindings
  const handleChangeKeyBindings = useCallback((next: KeyBindingsMap) => {
    setKeyBindings(next);
    saveKeyBindings(next);
  }, []);

  // Persist global settings
  const handleChangeGlobalSettings = useCallback((next: GlobalSettings) => {
    setGlobalSettings(next);
    saveGlobalSettings(next);
  }, []);

  // Local 2P keyboard streaming (only during live gameplay)
  useEffect(() => {
    if (screen !== 'game' || activeModal !== 'none' || socket.status !== 'connected') {
      pressedRef.current.clear();
      return;
    }

    const flushInputs = () => {
      const p1 = computePlayerInput(pressedRef.current, keyBindings.p1);
      const p2 = computePlayerInput(pressedRef.current, keyBindings.p2);
      const s1 = `${p1.move},${p1.turn},${p1.fire},${p1.useItem}`;
      const s2 = `${p2.move},${p2.turn},${p2.fire},${p2.useItem}`;
      if (s1 !== lastInputRef.current.p1) {
        lastInputRef.current.p1 = s1;
        socket.sendInput('p1', p1);
      }
      if (s2 !== lastInputRef.current.p2) {
        lastInputRef.current.p2 = s2;
        socket.sendInput('p2', p2);
      }
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (isBoundGameplayCode(e.code, keyBindings)) {
        e.preventDefault();
      }
      if (!pressedRef.current.has(e.code)) {
        pressedRef.current.add(e.code);
        flushInputs();
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (pressedRef.current.delete(e.code)) {
        flushInputs();
      }
    };

    const onBlur = () => {
      pressedRef.current.clear();
      flushInputs();
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
    };
  }, [screen, activeModal, keyBindings, socket.status, socket.sendInput]);

  const handleBackHome = useCallback(() => {
    setWsUrl(null);
    setMatchId(null);
    setSummaryDismissed(false);
    setActiveModal('none');
    setScreen('home');
    void refreshReplays();
  }, [refreshReplays]);

  const handleOpenReplays = useCallback(() => {
    setActiveModal('none');
    setScreen('replays');
    void refreshReplays();
  }, [refreshReplays]);

  const handleDeleteReplay = useCallback(async (id: string) => {
    try {
      await deleteReplay(id);
      setReplays((prev) => prev.filter((item) => item.match_id !== id));
    } catch (err) {
      setReplaysError(err instanceof Error ? err.message : '删除回放失败');
    }
  }, []);

  const handleStartMatch = async () => {
    setSubmitting(true);
    setSetupError(null);
    try {
      const payload = buildMatchConfigPayload(draft, bots);
      const created = await createMatch(payload, {
        saveReplay: globalSettings.autoSaveReplay,
      });
      setMatchId(created.match_id);
      setWsUrl(created.ws_url);
      setSummaryDismissed(false);
      setActiveModal('none');
      setScreen('game');
    } catch (err) {
      setSetupError(err instanceof Error ? err.message : '创建对局失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRestartMatch = () => {
    setSummaryDismissed(false);
    if (!matchId) {
      void handleStartMatch();
      return;
    }
    const sent = socket.sendControl({ type: 'control', action: 'restart' });
    if (!sent) {
      void handleStartMatch();
    }
  };

  const handleTogglePause = () => {
    if (!matchId) return;
    const sent = socket.sendControl({ type: 'control', action: 'toggle_pause' });
    if (!sent) {
      void controlMatch(matchId, { action: 'toggle_pause' });
    }
  };

  const handleSetSpeed = (speed: 1 | 2 | 4) => {
    if (!matchId) return;
    const sent = socket.sendControl({ type: 'control', speed });
    if (!sent) {
      void controlMatch(matchId, { type: 'control', speed });
    }
  };

  const initConfig = socket.initData?.config as Record<string, Record<string, unknown>> | undefined;
  const activeModeId: GameModeId =
    (initConfig?.mode?.mode_id as GameModeId | undefined) ?? draft.modeId;
  const activeMapSize: MapSize =
    (initConfig?.maze?.map_size as MapSize | undefined) ?? draft.mapSize;
  const hasMatch = Boolean(matchId && socket.initData);
  const showMatchSummary = Boolean(
    screen === 'game' &&
      hasMatch &&
      socket.stateData?.match_over &&
      activeModal === 'none' &&
      !summaryDismissed,
  );

  return (
    <>
      {screen === 'home' && (
        <HomeView
          selectedMode={draft.modeId}
          replayCount={replays.length}
          botCount={bots.length}
          keyBindings={keyBindings}
          onSelectMode={(mode) => setDraft((prev) => ({ ...prev, modeId: mode }))}
          onStartGame={() => {
            setSetupError(null);
            setScreen('setup');
          }}
          onOpenReplays={handleOpenReplays}
          onOpenSettings={() => setActiveModal('settings')}
        />
      )}

      {screen === 'setup' && (
        <ModeSetupView
          draft={draft}
          bots={bots}
          submitting={submitting}
          errorMessage={setupError}
          onChangeDraft={setDraft}
          onOpenKeys={() => setActiveModal('keys')}
          onBackHome={handleBackHome}
          onStartMatch={() => void handleStartMatch()}
        />
      )}

      {screen === 'replays' && (
        <ReplayListView
          replays={replays}
          loading={replaysLoading}
          errorMessage={replaysError}
          onRefresh={() => void refreshReplays()}
          onSelectReplay={(id) => {
            setActiveReplayId(id);
            setScreen('replay_player');
          }}
          onDeleteReplay={handleDeleteReplay}
          onBackHome={handleBackHome}
        />
      )}

      {screen === 'replay_player' && activeReplayId && (
        <ReplayPlayerView
          matchId={activeReplayId}
          onBackList={handleOpenReplays}
          onBackHome={handleBackHome}
        />
      )}

      {screen === 'game' && (
        <div className="h-screen w-screen overflow-hidden flex bg-[#f3f3f1] text-zinc-900 select-none relative">
          {/* Left Main Column: TopBar + Battlefield + Spacious BottomBar */}
          <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
            <TopBar
              modeId={activeModeId}
              mapSize={activeMapSize}
              cols={socket.initData?.map.cols ?? 16}
              rows={socket.initData?.map.rows ?? 11}
              round={socket.stateData?.round ?? 1}
              totalRounds={socket.stateData?.total_rounds ?? draft.ffaNumRounds}
              timeLeft={socket.stateData?.time_left ?? 0}
              paused={socket.stateData?.paused ?? false}
              speed={socket.stateData?.speed ?? 1}
              finalShowdown={socket.stateData?.final_showdown ?? false}
              hasMatch={hasMatch}
              socketStatus={socket.status}
              onTogglePause={handleTogglePause}
              onSetSpeed={handleSetSpeed}
              onOpenKeys={() => setActiveModal('keys')}
              onOpenSetup={() => {
                setWsUrl(null);
                setMatchId(null);
                setScreen('setup');
              }}
              onBackHome={handleBackHome}
            />

            <main className="flex-1 min-h-0 min-w-0 overflow-hidden">
              <ArenaCanvas
                modeId={activeModeId}
                mapInfo={socket.initData?.map ?? null}
                stateData={socket.stateData}
                eventLasers={socket.eventLasers}
                explosions={socket.explosions}
                killFeed={socket.killFeed}
                onOpenSetup={() => setScreen('setup')}
                onShowSummary={() => setSummaryDismissed(false)}
              />
            </main>

            <BottomBar
              modeId={activeModeId}
              standings={socket.stateData?.standings ?? []}
              tanks={socket.stateData?.tanks ?? []}
              keyBindings={keyBindings}
              hasMatch={hasMatch}
              onOpenKeys={() => setActiveModal('keys')}
            />
          </div>

          {/* Right Ultra-Clean Dark Ranking Rail */}
          <Sidebar
            modeId={activeModeId}
            tanks={socket.stateData?.tanks ?? []}
            standings={socket.stateData?.standings ?? []}
            scoreboardSchema={socket.initData?.scoreboard_schema ?? []}
            hasMatch={hasMatch}
          />

          <MatchSummaryModal
            open={showMatchSummary}
            modeId={activeModeId}
            totalRounds={socket.stateData?.total_rounds ?? draft.ffaNumRounds}
            elapsed={socket.stateData?.elapsed ?? 0}
            standings={socket.stateData?.standings ?? []}
            tanks={socket.stateData?.tanks ?? []}
            scoreboardSchema={socket.initData?.scoreboard_schema ?? []}
            onViewBattlefield={() => setSummaryDismissed(true)}
            onOpenSetup={() => {
              setWsUrl(null);
              setMatchId(null);
              setScreen('setup');
            }}
            onRestart={handleRestartMatch}
            onBackHome={handleBackHome}
          />
        </div>
      )}

      {/* Global Modals */}
      <GlobalSettingsModal
        open={activeModal === 'settings'}
        settings={globalSettings}
        keyBindings={keyBindings}
        onChangeSettings={handleChangeGlobalSettings}
        onOpenKeybindings={() => setActiveModal('keys')}
        onClose={() => setActiveModal('none')}
      />

      <KeybindingsModal
        open={activeModal === 'keys'}
        bindings={keyBindings}
        onChangeBindings={handleChangeKeyBindings}
        onClose={() => setActiveModal('none')}
      />
    </>
  );
}

export default App;
