'use client';

import React, { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import Image from 'next/image';
import { CheckIcon, RefreshIcon } from '@/components/ui/icons';

/*
 * An illustration of one recommendation with a sample wardrobe of real CC0 photos
 * (public/images/wardrobe/SOURCE.md). It is scripted, not a live API call, and says so.
 * Agent labels match RecommendationView.AGENT_LABELS.
 */

interface Garment {
  id: string;
  label: string;
}

const WARDROBE: Garment[] = [
  { id: 'ao-so-mi-trang', label: 'Áo sơ mi ren trắng' },
  { id: 'ao-len-do', label: 'Áo len cổ lọ đỏ' },
  { id: 'ao-hoa-tim', label: 'Áo hoa tím' },
  { id: 'quan-ong-rong-den', label: 'Quần ống rộng xanh rêu' },
  { id: 'quan-jeans', label: 'Quần jeans xanh' },
  { id: 'chan-vay-xanh', label: 'Chân váy xanh nhạt' },
  { id: 'vay-lien-hong', label: 'Váy liền hồng sẫm' },
  { id: 'ao-mang-to-be', label: 'Áo măng tô be' },
  { id: 'blazer-kem', label: 'Blazer kem' },
  { id: 'giay-cao-got', label: 'Giày cao gót kem' },
  { id: 'giay-the-thao', label: 'Giày thể thao' },
  { id: 'giay-bup-be', label: 'Giày búp bê be' },
];

interface Scenario {
  id: string;
  chip: string;
  query: string;
  context: string[];
  picks: string[];
  explanation: string;
}

const SCENARIOS: Scenario[] = [
  {
    id: 'interview',
    chip: 'Phỏng vấn sáng thứ hai',
    query: 'Sáng thứ hai đi phỏng vấn ở văn phòng, trời mát, muốn lịch sự nhưng không quá cứng',
    context: ['Phỏng vấn', 'Buổi sáng', 'Trời mát', 'Trang trọng vừa'],
    picks: ['ao-so-mi-trang', 'quan-ong-rong-den', 'blazer-kem', 'giay-bup-be'],
    explanation:
      'Sơ mi ren trắng và quần ống rộng màu trầm tạo nền gọn gàng; blazer kem thêm vẻ chỉn chu mà không cứng; giày búp bê êm chân cho cả buổi sáng.',
  },
  {
    id: 'cafe',
    chip: 'Cà phê ở Đà Lạt',
    query: 'Cuối tuần đi cà phê ngoài trời ở Đà Lạt, se lạnh, muốn thoải mái mà vẫn có điểm nhấn',
    context: ['Cà phê', 'Ngoài trời', 'Se lạnh', 'Thoải mái'],
    picks: ['ao-len-do', 'quan-jeans', 'ao-mang-to-be', 'giay-the-thao'],
    explanation:
      'Áo len đỏ là điểm nhấn ấm áp cho tiết trời se lạnh; jeans và măng tô be cân bằng màu sắc; giày thể thao hợp đi bộ dạo phố.',
  },
  {
    id: 'party',
    chip: 'Tiệc sinh nhật tối',
    query: 'Tối thứ sáu dự tiệc sinh nhật bạn thân trong nhà hàng, muốn nổi bật một chút',
    context: ['Tiệc tối', 'Trong nhà', 'Nổi bật', 'Trang trọng'],
    picks: ['vay-lien-hong', 'blazer-kem', 'giay-cao-got'],
    explanation:
      'Váy liền hồng sẫm đủ nổi bật cho buổi tiệc; blazer kem khoác ngoài cho phòng máy lạnh; giày cao gót kem nối liền tông sáng của blazer.',
  },
];

const AGENT_STEPS = [
  { label: 'Hiểu yêu cầu', detail: 'Dịp, thời gian, thời tiết, mức trang trọng' },
  { label: 'Tìm trong tủ đồ', detail: '12 món đã xác nhận' },
  { label: 'Phối và chấm điểm', detail: 'Màu sắc, độ trang trọng, đủ bộ' },
  { label: 'Theo gu của bạn', detail: 'Sở thích và các lần chấm sao' },
  { label: 'Kiểm tra và tổng hợp', detail: 'Chỉ món có thật, kèm lý do' },
];

// Phases: 0 typing, 1-5 agent steps, 6 picks highlighted, 7 outfit shown.
const FINAL_PHASE = 7;
const STEP_MS = 520;
const TYPE_MS = 22;

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

function subscribeToMotionPreference(onChange: () => void): () => void {
  const query = window.matchMedia?.(REDUCED_MOTION_QUERY);
  query?.addEventListener?.('change', onChange);
  return () => query?.removeEventListener?.('change', onChange);
}

function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeToMotionPreference,
    () => window.matchMedia?.(REDUCED_MOTION_QUERY).matches ?? false,
    () => false
  );
}

export function StylistDemo() {
  const reduced = usePrefersReducedMotion();
  const [scenarioIndex, setScenarioIndex] = useState(0);
  const [run, setRun] = useState(0);
  const [autoplay, setAutoplay] = useState(true);
  const [finishedRun, setFinishedRun] = useState<string | null>(null);
  const runKey = `${scenarioIndex}-${run}-${reduced ? 'still' : 'motion'}`;

  // Autoplay moves to the next occasion a while after each outfit appears.
  useEffect(() => {
    if (!autoplay || reduced || finishedRun !== runKey) return;
    const timer = window.setTimeout(() => setScenarioIndex((index) => (index + 1) % SCENARIOS.length), 5200);
    return () => window.clearTimeout(timer);
  }, [autoplay, reduced, finishedRun, runKey]);

  const choose = (index: number) => {
    setAutoplay(false);
    setScenarioIndex(index);
    setRun((value) => value + 1);
  };

  return (
    <div className="rounded-[2rem] border border-white/10 bg-white/[0.04] p-4 sm:p-6 lg:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Chọn một dịp" className="flex flex-wrap gap-2">
          {SCENARIOS.map((item, index) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={index === scenarioIndex}
              onClick={() => choose(index)}
              className={`rounded-full px-4 py-2 text-sm font-semibold transition-colors ${
                index === scenarioIndex
                  ? 'bg-paper text-ink'
                  : 'border border-white/15 text-[#D9D1C6] hover:border-white/40 hover:text-paper'
              }`}
            >
              {item.chip}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() => {
            setAutoplay(false);
            setRun((value) => value + 1);
          }}
          className="inline-flex items-center gap-1.5 rounded-full px-3 py-2 text-sm font-semibold text-[#E3B79F] hover:text-paper"
        >
          <RefreshIcon size={15} />
          Xem lại
        </button>
      </div>

      <DemoRun
        key={runKey}
        scenario={SCENARIOS[scenarioIndex]}
        still={reduced}
        onFinished={() => setFinishedRun(runKey)}
      />

      <p className="mt-5 text-xs text-[#8F877C]">
        Ví dụ minh họa với tủ đồ mẫu gồm ảnh thật (bộ dữ liệu CC0). Trong ứng dụng, mỗi lần hỏi trả về tối đa ba bộ phối
        từ chính tủ đồ của bạn.
      </p>
    </div>
  );
}

/** One playback of a scenario; remounted (by key) for every run, so it starts from its initial state. */
function DemoRun({ scenario, still, onFinished }: { scenario: Scenario; still: boolean; onFinished: () => void }) {
  const [phase, setPhase] = useState(still ? FINAL_PHASE : 0);
  const [typed, setTyped] = useState(still ? scenario.query.length : 0);
  const garments = useMemo(() => new Map(WARDROBE.map((garment) => [garment.id, garment])), []);

  useEffect(() => {
    if (still) {
      onFinished();
      return;
    }
    const timers: number[] = [];
    const typingDone = scenario.query.length * TYPE_MS;
    for (let index = 1; index <= scenario.query.length; index += 1) {
      timers.push(window.setTimeout(() => setTyped(index), index * TYPE_MS));
    }
    for (let step = 1; step <= FINAL_PHASE; step += 1) {
      timers.push(
        window.setTimeout(() => {
          setPhase(step);
          if (step === FINAL_PHASE) onFinished();
        }, typingDone + step * STEP_MS)
      );
    }
    return () => timers.forEach((timer) => window.clearTimeout(timer));
    // Runs once per mount; the parent remounts this component for every playback.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const picked = phase >= 6 ? new Set(scenario.picks) : new Set<string>();

  return (
    <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.25fr)_minmax(0,0.95fr)]">
      {/* 1. The question and the agents at work */}
      <div className="space-y-4">
        <div className="rounded-2xl bg-paper p-4 text-ink">
          <p className="text-xs font-semibold text-muted">Bạn hỏi</p>
          <p className="mt-1.5 min-h-[4.5rem] text-[0.9375rem] leading-relaxed">
            {scenario.query.slice(0, typed)}
            {typed < scenario.query.length && (
              <span className="motion-loop ml-0.5 inline-block h-4 w-px translate-y-0.5 animate-pulse bg-ink" />
            )}
          </p>
          <div className="mt-3 flex min-h-[1.75rem] flex-wrap gap-1.5">
            {phase >= 1 &&
              scenario.context.map((tag) => (
                <span key={tag} className="animate-pop rounded-full bg-accent-soft px-2.5 py-1 text-xs font-semibold text-accent">
                  {tag}
                </span>
              ))}
          </div>
        </div>
        <ol className="space-y-1.5" aria-label="Năm tác tử">
          {AGENT_STEPS.map((step, index) => {
            const state = phase > index + 1 ? 'done' : phase === index + 1 ? 'active' : 'waiting';
            return (
              <li
                key={step.label}
                className={`flex items-center gap-3 rounded-xl px-3 py-2.5 transition-colors duration-300 ${
                  state === 'active' ? 'bg-white/10' : ''
                }`}
              >
                <span
                  className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[0.6875rem] font-bold transition-colors duration-300 ${
                    state === 'waiting' ? 'border border-white/20 text-[#8F877C]' : 'bg-[#E3B79F] text-ink'
                  }`}
                >
                  {state === 'done' ? <CheckIcon size={12} /> : index + 1}
                </span>
                <span className="min-w-0">
                  <span className={`block text-sm font-semibold ${state === 'waiting' ? 'text-[#8F877C]' : 'text-paper'}`}>
                    {step.label}
                  </span>
                  <span className="block truncate text-xs text-[#A79F94]">{step.detail}</span>
                </span>
              </li>
            );
          })}
        </ol>
      </div>

      {/* 2. The wardrobe, with the chosen garments lifted out */}
      <div>
        <p className="mb-3 text-xs font-semibold text-[#A79F94]">Tủ đồ mẫu · 12 món</p>
        <ul className="grid grid-cols-4 gap-2 sm:gap-2.5">
          {WARDROBE.map((garment) => {
            const isPicked = picked.has(garment.id);
            const dimmed = phase >= 6 && !isPicked;
            return (
              <li
                key={garment.id}
                className={`relative aspect-[4/5] overflow-hidden rounded-xl bg-white/5 transition-all duration-500 ${
                  isPicked ? 'z-10 scale-[1.06] ring-2 ring-[#E3B79F] ring-offset-2 ring-offset-ink' : ''
                } ${dimmed ? 'opacity-30 grayscale' : ''} ${phase === 2 ? 'opacity-90' : ''}`}
              >
                <Image
                  src={`/images/wardrobe/${garment.id}.webp`}
                  alt={garment.label}
                  fill
                  sizes="(min-width: 1024px) 110px, 22vw"
                  className="object-cover"
                />
                {isPicked && (
                  <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-[#E3B79F] text-ink">
                    <CheckIcon size={11} />
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </div>

      {/* 3. The outfit */}
      <div className="flex">
        {phase >= FINAL_PHASE ? (
          <article className="animate-pop flex w-full flex-col rounded-2xl bg-paper p-5 text-ink">
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold text-muted">Bộ phối số 1</p>
              <span className="rounded-full bg-success-soft px-2 py-0.5 text-[0.6875rem] font-semibold text-success">
                Từ tủ đồ của bạn
              </span>
            </div>
            <ul className="mt-4 grid grid-cols-2 gap-2">
              {scenario.picks.map((id) => {
                const garment = garments.get(id);
                if (!garment) return null;
                return (
                  <li key={id} className="overflow-hidden rounded-xl border border-line bg-sunken">
                    <div className="relative aspect-square">
                      <Image src={`/images/wardrobe/${id}.webp`} alt="" fill sizes="120px" className="object-cover" />
                    </div>
                    <p className="px-2 py-1.5 text-xs font-medium leading-snug text-ink">{garment.label}</p>
                  </li>
                );
              })}
            </ul>
            <p className="mt-4 text-sm leading-relaxed text-ink-2">{scenario.explanation}</p>
          </article>
        ) : (
          <div className="flex w-full items-center justify-center rounded-2xl border border-dashed border-white/15 p-6 text-center text-sm text-[#A79F94]">
            {phase === 0 ? 'Đang đọc câu hỏi…' : 'Các tác tử đang làm việc…'}
          </div>
        )}
      </div>
    </div>
  );
}
