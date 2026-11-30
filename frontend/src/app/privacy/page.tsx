import React from 'react';
import Link from 'next/link';
import { BrandMark } from '@/components/navigation/AppHeader';

export const metadata = {
  title: 'Quyền riêng tư',
  description: 'Dữ liệu được lưu, những dịch vụ nhận ảnh của bạn và cách xóa dữ liệu.',
};

// Keep this page in step with the deployed configuration: if a provider setting
// changes (VISION_PROVIDER, CONTEXT_PROVIDER, TRYON_PROVIDER, WEATHER_PROVIDER, quotas
// or backup retention), update the matching section.
const UPDATED = '30/11/2026';

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold text-ink">{title}</h2>
      <div className="space-y-3 text-[0.9375rem] leading-relaxed text-ink-2">{children}</div>
    </section>
  );
}

export default function PrivacyPage() {
  return (
    <div className="min-h-screen bg-paper px-4 py-10 text-ink sm:py-14">
      <div className="mx-auto w-full max-w-2xl">
        <BrandMark className="mb-8" />
        <h1 className="display text-[2rem] sm:text-[2.5rem]">Quyền riêng tư</h1>
        <p className="mt-2 text-sm text-muted">Cập nhật ngày {UPDATED}. Áp dụng cho giai đoạn thử nghiệm.</p>

        <div className="mt-8 space-y-9">
          <Section title="Những gì được lưu">
            <ul className="list-disc space-y-2 pl-5">
              <li>
                <strong>Tài khoản:</strong> email, tên hiển thị (nếu bạn nhập) và mật khẩu. Mật khẩu chỉ được lưu dưới
                dạng mã băm, không ai đọc lại được. Email được dùng để xác nhận tài khoản và gửi liên kết đặt lại mật
                khẩu khi bạn yêu cầu, không dùng để gửi quảng cáo.
              </li>
              <li>
                <strong>Ảnh tủ đồ:</strong> ảnh gốc bạn tải lên được tự động xóa sau khoảng một ngày. Hệ thống giữ ảnh
                cắt và ảnh thu nhỏ của từng món đồ bạn đã xác nhận, cùng các thuộc tính như loại, màu và chất liệu.
              </li>
              <li>
                <strong>Ảnh toàn thân để mặc thử:</strong> chỉ khi bạn tự tải lên và đồng ý, cùng các ảnh mặc thử tạo từ
                ảnh đó.
              </li>
              <li>
                <strong>Hoạt động phối đồ:</strong> câu bạn hỏi, địa điểm nếu bạn nhập, các bộ phối được gợi ý, điểm đánh
                giá 1–5, bộ đã lưu, lần đã mặc và các sở thích bạn chọn trong mục Gu của tôi.
              </li>
            </ul>
            <p>
              Trước khi lưu hoặc gửi đi, ảnh được xoay đúng chiều và xóa thông tin đi kèm trong tệp, gồm vị trí GPS và
              thông tin máy chụp. Ảnh được lưu riêng tư: chỉ tài khoản của bạn xem được.
            </p>
          </Section>

          <Section title="Những dịch vụ nhận dữ liệu của bạn">
            <p>Để phân tích ảnh, hiểu câu hỏi và tạo ảnh mặc thử, ứng dụng gửi dữ liệu cho các dịch vụ sau:</p>
            <ul className="list-disc space-y-2 pl-5">
              <li>
                <strong>Google (Gemini API):</strong> ảnh tủ đồ để nhận diện món đồ và thuộc tính của chúng, cùng câu bạn
                hỏi và địa điểm bạn nhập để hiểu dịp, thời tiết và yêu cầu.
              </li>
              <li>
                <strong>fal.ai (FLUX VTO):</strong> ảnh toàn thân của bạn hoặc ảnh người mẫu có sẵn, cùng ảnh các món đồ
                trong bộ phối, mỗi khi bạn tạo ảnh mặc thử.
              </li>
              <li>
                <strong>Open-Meteo:</strong> tên địa điểm bạn nhập, để lấy dự báo thời tiết. Không gửi ảnh.
              </li>
              <li>
                <strong>Dịch vụ gửi email:</strong> địa chỉ email của bạn và nội dung thư xác nhận tài khoản hoặc đặt lại
                mật khẩu, chỉ khi hệ thống cần gửi các thư đó.
              </li>
            </ul>
            <p>
              Các dịch vụ này xử lý dữ liệu theo điều khoản của họ. Ứng dụng không dùng dữ liệu của bạn cho quảng cáo và
              không chia sẻ cho bên nào khác.
            </p>
          </Section>

          <Section title="Dữ liệu dùng cho khóa luận">
            <p>
              Ứng dụng là sản phẩm khóa luận tốt nghiệp. Nhóm thực hiện dùng số liệu sử dụng, điểm đánh giá và thời gian
              phản hồi để đánh giá hệ thống. Kết quả chỉ được trình bày ở dạng tổng hợp, không kèm ảnh, email hay thông
              tin nhận dạng bạn.
            </p>
          </Section>

          <Section title="Cách xóa dữ liệu">
            <ul className="list-disc space-y-2 pl-5">
              <li>
                <strong>Một lượt tải ảnh chưa xác nhận:</strong> chọn hủy trong màn hình xem lại. Các ảnh của lượt đó bị
                xóa ngay.
              </li>
              <li>
                <strong>Một món đồ:</strong> xóa trong Tủ đồ. Món đó không còn được dùng để gợi ý; ảnh và thông tin của nó
                vẫn được giữ để các bộ phối cũ trong mục Đã lưu hiển thị đúng.
              </li>
              <li>
                <strong>Ảnh toàn thân:</strong> xóa trong cửa sổ mặc thử. Ảnh đó và mọi ảnh mặc thử tạo từ nó đều bị xóa.
              </li>
              <li>
                <strong>Toàn bộ tài khoản:</strong> vào trang Tài khoản, chọn Xóa tài khoản và nhập mật khẩu. Tài khoản
                cùng toàn bộ ảnh, tủ đồ, bộ phối, đánh giá và lịch sử bị xóa ngay; không thể hoàn tác.
              </li>
            </ul>
            <p>
              Trước khi xóa, bạn có thể tải toàn bộ dữ liệu của mình về dạng tệp zip, cũng trong trang Tài khoản.
            </p>
            <p>
              Hệ thống sao lưu mỗi đêm và giữ 14 bản gần nhất, nên dữ liệu đã xóa có thể còn trong bản sao lưu tối đa 14
              ngày trước khi biến mất hẳn.
            </p>
          </Section>

          <Section title="Đăng nhập">
            <p>
              Ứng dụng dùng một cookie đăng nhập, có hiệu lực 14 ngày hoặc đến khi bạn đăng xuất. Không có cookie quảng
              cáo hay theo dõi.
            </p>
          </Section>
        </div>

        <p className="mt-10 text-sm">
          <Link href="/chat" className="font-semibold text-accent underline-offset-4 hover:underline">
            Quay lại ứng dụng
          </Link>
        </p>
      </div>
    </div>
  );
}
