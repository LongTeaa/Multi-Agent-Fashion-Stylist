import React from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { BrandMark } from '@/components/navigation/AppHeader';
import { RotatingOccasion } from '@/components/landing/HeroMotion';
import { StylistDemo } from '@/components/landing/StylistDemo';
import {
  ArrowRightIcon,
  CameraIcon,
  CheckIcon,
  HangerIcon,
  LooksIcon,
  RefreshIcon,
  StarIcon,
} from '@/components/ui/icons';
import { OCCASION_SHORTCUTS } from '@/lib/occasions';

// Every statement on this page describes what the product does today.
// Garment photos are CC0 (public/images/wardrobe/SOURCE.md).

export function LandingHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-line/70 bg-paper/85 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
        <BrandMark />
        <nav aria-label="Giới thiệu" className="hidden items-center gap-7 text-sm font-medium text-ink-2 md:flex">
          <a href="#cach-hoat-dong" className="hover:text-ink">Cách hoạt động</a>
          <a href="#ben-trong" className="hover:text-ink">Xem thử</a>
          <a href="#hoi-dap" className="hover:text-ink">Hỏi đáp</a>
        </nav>
        <div className="flex items-center gap-2">
          <Link href="/login" className="btn btn-ghost btn-sm hidden sm:inline-flex">Đăng nhập</Link>
          <Link href="/register" className="btn btn-primary btn-sm">Tạo tài khoản</Link>
        </div>
      </div>
    </header>
  );
}

function GarmentTile({ src, label, className = '' }: { src: string; label: string; className?: string }) {
  return (
    <div className={`w-[7.5rem] rounded-2xl border border-line bg-surface p-1.5 shadow-[0_18px_40px_-22px_rgba(28,25,22,0.55)] sm:w-[8.5rem] ${className}`}>
      <div className="relative aspect-[4/5] overflow-hidden rounded-xl bg-sunken">
        <Image src={src} alt="" fill sizes="136px" className="object-cover" />
      </div>
      <p className="px-1 pb-0.5 pt-1.5 text-[0.6875rem] font-semibold leading-tight text-ink">{label}</p>
    </div>
  );
}

export function Hero() {
  return (
    <section className="relative overflow-hidden">
      {/* Soft colour fields behind the hero */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -left-40 -top-40 h-[32rem] w-[32rem] rounded-full bg-accent-soft/70 blur-3xl" />
        <div className="absolute -bottom-48 right-[-10rem] h-[30rem] w-[30rem] rounded-full bg-[#EADFD0] blur-3xl" />
      </div>

      <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-4 pb-16 pt-12 sm:px-6 sm:pt-16 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:gap-12 lg:pb-24 lg:pt-20">
        <div className="animate-rise">
          <p className="inline-flex items-center gap-2 rounded-full border border-line bg-surface/70 px-3 py-1 text-[0.8125rem] font-semibold text-ink-2">
            <span className="h-1.5 w-1.5 rounded-full bg-success" />
            Đang thử nghiệm · phối từ chính tủ đồ của bạn
          </p>
          <h1 className="display mt-6 text-[2.7rem] sm:text-[3.6rem] lg:text-[4.4rem]">
            Mặc gì để <RotatingOccasion />?
            <span className="mt-1 block">Hỏi tủ đồ của bạn.</span>
          </h1>
          <p className="mt-6 max-w-xl text-[1.0625rem] leading-relaxed text-ink-2">
            Chụp quần áo bạn đang có, nói dịp và thời tiết bằng tiếng Việt, nhận bộ phối kèm lời giải thích. Mọi món
            trong bộ phối đều là món có thật trong tủ đồ của bạn.
          </p>
          <div className="mt-9 flex flex-wrap items-center gap-3">
            <Link href="/register" className="btn btn-primary btn-lg">
              Bắt đầu ngay
              <ArrowRightIcon size={18} />
            </Link>
            <a href="#ben-trong" className="btn btn-secondary btn-lg">Xem cách hoạt động</a>
          </div>
          <p className="mt-5 text-sm text-muted">Trong giai đoạn thử nghiệm, tài khoản mới cần mã mời.</p>
        </div>

        <HeroVisual />
      </div>
    </section>
  );
}

function HeroVisual() {
  return (
    <div className="relative mx-auto w-full max-w-[28rem] animate-rise lg:max-w-none" aria-hidden="true">
      <div className="relative ml-auto aspect-[4/5] w-[82%] overflow-hidden rounded-[2.25rem] border border-line bg-sunken shadow-[0_40px_90px_-45px_rgba(28,25,22,0.55)]">
        <Image
          src="/images/model-lookbook.jpg"
          alt=""
          fill
          priority
          sizes="(min-width: 1024px) 420px, 75vw"
          className="object-cover object-top"
        />
        <div className="absolute inset-x-0 bottom-0 h-1/3 bg-gradient-to-t from-ink/30 to-transparent" />
      </div>

      <div className="absolute left-0 top-6 max-w-[15rem] rounded-2xl border border-line bg-surface/95 p-3.5 text-sm shadow-lg backdrop-blur">
        <p className="text-xs font-semibold text-muted">Bạn hỏi</p>
        <p className="mt-1 leading-snug text-ink">Sáng thứ hai đi phỏng vấn, trời mát, muốn lịch sự mà không cứng.</p>
      </div>

      <GarmentTile
        src="/images/wardrobe/blazer-kem.webp"
        label="Blazer kem"
        className="motion-loop absolute bottom-28 left-1 animate-float [--tilt:-4deg] sm:left-2"
      />
      <GarmentTile
        src="/images/wardrobe/giay-bup-be.webp"
        label="Giày búp bê be"
        className="motion-loop absolute -bottom-6 left-24 animate-float-slow [--tilt:3deg] sm:left-36"
      />
    </div>
  );
}

export function OccasionMarquee() {
  const labels = OCCASION_SHORTCUTS.map((shortcut) => shortcut.label);
  const row = [...labels, 'Phỏng vấn sáng thứ hai', 'Đám cưới buổi tối', 'Dạo phố cuối tuần'];
  return (
    <section aria-label="Những dịp bạn có thể hỏi" className="overflow-hidden border-y border-line bg-surface py-4">
      <div className="motion-loop flex w-max animate-marquee gap-3 hover:[animation-play-state:paused]">
        {[...row, ...row].map((label, index) => (
          <span
            key={`${label}-${index}`}
            aria-hidden={index >= row.length ? 'true' : undefined}
            className="whitespace-nowrap rounded-full border border-line bg-paper px-4 py-1.5 text-sm font-medium text-ink-2"
          >
            {label}
          </span>
        ))}
      </div>
    </section>
  );
}

const FACTS = [
  { value: '5', label: 'tác tử chuyên trách xử lý mỗi yêu cầu' },
  { value: '3', label: 'bộ phối tối đa mỗi lần, xếp hạng và kèm lý do' },
  { value: '0', label: 'món đồ bịa ra: chỉ dùng món bạn thật sự có' },
  { value: '1–5', label: 'sao để ứng dụng học dần gu của bạn' },
];

export function Facts() {
  return (
    <section className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-10 lg:grid-cols-4">
        {FACTS.map((fact) => (
          <div key={fact.label} className="border-l-2 border-accent/40 pl-4">
            <dt className="display text-[2.75rem] leading-none text-ink sm:text-[3.25rem]">{fact.value}</dt>
            <dd className="mt-2 text-sm leading-relaxed text-ink-2">{fact.label}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

const STEPS = [
  {
    icon: CameraIcon,
    title: 'Chụp tủ đồ',
    body: 'Tải lên ảnh từng món, ảnh nhiều món hoặc ảnh bạn đang mặc. Hệ thống tách từng món và nhận diện loại, màu, họa tiết, chất liệu; bạn xem lại rồi xác nhận.',
    image: '/images/wardrobe/ao-len-do.webp',
  },
  {
    icon: LooksIcon,
    title: 'Hỏi bằng tiếng Việt',
    body: 'Nói dịp, thời gian và nơi bạn đến, như “tối mai đi ăn cưới ở Đà Lạt”. Thời tiết được lấy theo địa điểm, nếu bạn nhập.',
    image: '/images/wardrobe/ao-mang-to-be.webp',
  },
  {
    icon: HangerIcon,
    title: 'Nhận bộ phối',
    body: 'Tối đa ba bộ, xếp hạng, mỗi bộ kèm lý do. Bạn có thể lưu, đánh dấu đã mặc hoặc mặc thử trên người mẫu và ảnh của chính mình.',
    image: '/images/wardrobe/vay-lien-hong.webp',
  },
];

export function HowItWorks() {
  return (
    <section id="cach-hoat-dong" className="scroll-mt-20 border-t border-line bg-surface">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24">
        <div className="max-w-2xl">
          <p className="eyebrow">Cách hoạt động</p>
          <h2 className="display mt-3 text-[2rem] sm:text-[2.75rem]">Ba bước, từ tủ quần áo đến bộ phối</h2>
        </div>
        <ol className="mt-12 grid gap-6 md:grid-cols-3">
          {STEPS.map((step, index) => {
            const Icon = step.icon;
            return (
              <li key={step.title} className="group card overflow-hidden">
                <div className="relative h-44 overflow-hidden bg-sunken">
                  <Image
                    src={step.image}
                    alt=""
                    fill
                    sizes="(min-width: 768px) 360px, 90vw"
                    className="object-cover transition-transform duration-700 group-hover:scale-105"
                  />
                  <div className="absolute inset-0 bg-gradient-to-t from-ink/55 via-ink/10 to-transparent" />
                  <span className="display absolute bottom-3 left-5 text-[2.5rem] leading-none text-paper">
                    {String(index + 1).padStart(2, '0')}
                  </span>
                  <span className="absolute right-4 top-4 flex h-10 w-10 items-center justify-center rounded-full bg-paper/95 text-ink">
                    <Icon size={18} />
                  </span>
                </div>
                <div className="p-6">
                  <h3 className="text-lg font-semibold text-ink">{step.title}</h3>
                  <p className="mt-2 text-[0.9375rem] leading-relaxed text-ink-2">{step.body}</p>
                </div>
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}

export function Demo() {
  return (
    <section id="ben-trong" className="scroll-mt-20 bg-ink text-paper">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24">
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:items-end">
          <div>
            <p className="text-[0.8125rem] font-semibold text-[#E3B79F]">Bên trong một lần gợi ý</p>
            <h2 className="display mt-3 text-[2rem] text-paper sm:text-[2.75rem]">Năm tác tử, mỗi tác tử một việc</h2>
          </div>
          <p className="text-[0.9375rem] leading-relaxed text-[#D9D1C6]">
            Chọn một dịp và xem yêu cầu đi qua từng tác tử: hiểu câu hỏi, tìm trong tủ đồ, phối và chấm điểm, điều chỉnh
            theo gu, rồi kiểm tra lại. Khi tủ đồ chưa đủ món, hệ thống nới điều kiện có giới hạn và nói rõ cho bạn biết,
            thay vì tự bịa ra món đồ.
          </p>
        </div>
        <div className="mt-10">
          <StylistDemo />
        </div>
      </div>
    </section>
  );
}

const FEATURES = [
  {
    icon: StarIcon,
    title: 'Học theo gu của bạn',
    body: 'Chọn phong cách và bảng màu bạn thích. Thỉnh thoảng ứng dụng hỏi bạn chấm một bộ từ 1 đến 5 sao; các lần gợi ý sau dựa vào đó.',
  },
  {
    icon: RefreshIcon,
    title: 'Không lặp lại bộ vừa mặc',
    body: 'Những món bạn đã đánh dấu là vừa mặc được ưu tiên thấp hơn, để tủ đồ được dùng đều hơn.',
  },
  {
    icon: LooksIcon,
    title: 'Mặc thử trước khi chọn',
    body: 'Xem bộ phối trên người mẫu có sẵn hoặc trên ảnh toàn thân của bạn. Nếu không tạo được ảnh, bạn vẫn nhận bảng phối đồ từ chính ảnh món đồ.',
  },
  {
    icon: CheckIcon,
    title: 'Ảnh của bạn là của bạn',
    body: 'Ảnh lưu riêng tư theo tài khoản, đã xóa vị trí GPS. Bạn tải được toàn bộ dữ liệu về và tự xóa tài khoản bất cứ lúc nào.',
  },
];

export function Features() {
  return (
    <section className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24">
      <div className="grid gap-12 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:gap-16">
        <div className="lg:sticky lg:top-28 lg:self-start">
          <p className="eyebrow">Vì sao dùng</p>
          <h2 className="display mt-3 text-[2rem] sm:text-[2.75rem]">Gợi ý cho đúng con người và đúng tủ đồ</h2>
          <p className="mt-4 text-[0.9375rem] leading-relaxed text-ink-2">
            Không phải ảnh mẫu trên mạng, không phải danh sách để mua thêm: mỗi bộ phối được ghép từ những món bạn thật sự
            sở hữu.
          </p>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {FEATURES.map((feature) => {
            const Icon = feature.icon;
            return (
              <div key={feature.title} className="card p-6 transition-shadow hover:shadow-[0_24px_50px_-32px_rgba(28,25,22,0.45)]">
                <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent-soft text-accent">
                  <Icon size={20} />
                </span>
                <h3 className="mt-5 font-semibold text-ink">{feature.title}</h3>
                <p className="mt-1.5 text-[0.9375rem] leading-relaxed text-ink-2">{feature.body}</p>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

const QUESTIONS = [
  {
    q: 'Tôi cần chụp bao nhiêu món thì dùng được?',
    a: 'Để có bộ phối hoàn chỉnh, tủ đồ cần ít nhất một áo và một quần, hoặc một váy liền, cùng một đôi giày. Càng nhiều món, gợi ý càng đa dạng.',
  },
  {
    q: 'Nếu ứng dụng nhận diện sai màu hay loại món đồ thì sao?',
    a: 'Bạn xem lại từng món trước khi lưu vào tủ đồ, sửa vùng cắt nếu cần và chỉnh lại thông tin sau trong Tủ đồ.',
  },
  {
    q: 'Ứng dụng có bán quần áo hay gợi ý mua thêm không?',
    a: 'Không. Ứng dụng chỉ phối từ những món bạn đã có, không có cửa hàng, liên kết mua sắm hay quảng cáo.',
  },
  {
    q: 'Ảnh của tôi được gửi đi đâu?',
    a: 'Ảnh được gửi cho các dịch vụ xử lý ảnh bên ngoài để nhận diện món đồ và tạo ảnh mặc thử. Danh sách đầy đủ và cách xóa dữ liệu có trong trang Quyền riêng tư.',
    privacyLink: true,
  },
  {
    q: 'Tôi có thể xóa tài khoản không?',
    a: 'Có. Trong trang Tài khoản, bạn tải được toàn bộ dữ liệu của mình và xóa vĩnh viễn tài khoản cùng mọi ảnh và lịch sử.',
  },
  {
    q: 'Làm sao để có mã mời?',
    a: 'Trong giai đoạn thử nghiệm, nhóm thực hiện gửi mã mời cho người tham gia. Mỗi mã có số lượt dùng giới hạn.',
  },
];

export function Questions() {
  return (
    <section id="hoi-dap" className="scroll-mt-20 mx-auto max-w-3xl px-4 py-20 sm:px-6 lg:py-24">
      <p className="eyebrow text-center">Hỏi đáp</p>
      <h2 className="display mt-3 text-center text-[2rem] sm:text-[2.75rem]">Những câu hay được hỏi</h2>
      <div className="mt-10 divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface">
        {QUESTIONS.map((item) => (
          <details key={item.q} className="group px-6 py-5">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-4 font-semibold text-ink">
              {item.q}
              <span className="text-muted transition-transform group-open:rotate-90">
                <ArrowRightIcon size={16} />
              </span>
            </summary>
            <p className="mt-3 text-[0.9375rem] leading-relaxed text-ink-2">
              {item.a}
              {item.privacyLink && (
                <>
                  {' '}
                  <Link href="/privacy" className="font-semibold text-accent underline-offset-4 hover:underline">
                    Xem quyền riêng tư
                  </Link>
                </>
              )}
            </p>
          </details>
        ))}
      </div>
    </section>
  );
}

export function ClosingCta() {
  return (
    <section className="px-4 pb-20 sm:px-6">
      <div className="relative mx-auto max-w-6xl overflow-hidden rounded-[2.25rem] bg-accent px-8 py-14 text-paper sm:px-12">
        <div aria-hidden="true" className="pointer-events-none absolute -right-10 top-1/2 hidden -translate-y-1/2 gap-3 lg:flex">
          {['ao-so-mi-trang', 'quan-ong-rong-den', 'blazer-kem'].map((id, index) => (
            <div
              key={id}
              className="relative h-44 w-36 overflow-hidden rounded-2xl border-4 border-paper/90 shadow-xl"
              style={{ transform: `rotate(${(index - 1) * 6}deg) translateY(${index === 1 ? -14 : 8}px)` }}
            >
              <Image src={`/images/wardrobe/${id}.webp`} alt="" fill sizes="144px" className="object-cover" />
            </div>
          ))}
        </div>
        <div className="relative max-w-xl">
          <h2 className="display text-[2.1rem] text-paper sm:text-[2.6rem]">Mở tủ đồ, để bộ phối tự tìm đến bạn.</h2>
          <p className="mt-3 text-[0.9375rem] leading-relaxed text-[#F4E7DF]">
            Có mã mời? Tạo tài khoản trong một phút. Đã có tài khoản thì đăng nhập để tiếp tục.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link href="/register" className="btn btn-lg bg-paper text-ink hover:bg-surface">
              Tạo tài khoản
              <ArrowRightIcon size={18} />
            </Link>
            <Link href="/login" className="btn btn-lg border border-paper/40 text-paper hover:bg-white/10">
              Đăng nhập
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}

export function LandingFooter() {
  return (
    <footer className="border-t border-line">
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-8 text-sm text-muted sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <p>Sản phẩm khóa luận tốt nghiệp ngành Khoa học dữ liệu, 2026.</p>
        <nav aria-label="Liên kết cuối trang" className="flex gap-5">
          <Link href="/privacy" className="hover:text-ink">Quyền riêng tư</Link>
          <Link href="/login" className="hover:text-ink">Đăng nhập</Link>
          <Link href="/register" className="hover:text-ink">Tạo tài khoản</Link>
        </nav>
      </div>
    </footer>
  );
}
