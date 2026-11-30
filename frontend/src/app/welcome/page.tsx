import React from 'react';
import {
  ClosingCta,
  Demo,
  Facts,
  Features,
  Hero,
  HowItWorks,
  LandingFooter,
  LandingHeader,
  OccasionMarquee,
  Questions,
} from '@/components/landing/LandingSections';

export const metadata = {
  title: 'Phối đồ từ chính tủ đồ của bạn',
  description:
    'Chụp quần áo bạn đang có, mô tả dịp và thời tiết bằng tiếng Việt, nhận bộ phối kèm lời giải thích từ chính tủ đồ của bạn.',
};

/** Public landing page; static and independent of the API. */
export default function WelcomePage() {
  return (
    <div className="min-h-screen bg-paper text-ink">
      <LandingHeader />
      <main>
        <Hero />
        <OccasionMarquee />
        <Facts />
        <HowItWorks />
        <Demo />
        <Features />
        <Questions />
        <ClosingCta />
      </main>
      <LandingFooter />
    </div>
  );
}
