'use client';

import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import {
  ApiError,
  createTryOn,
  deleteTryOnAvatar,
  listTryOnAvatars,
  recordOutfitWorn,
  setOutfitBookmark,
  uploadTryOnAvatar,
} from '@/lib/api';
import { PrivateMediaImage } from '@/components/media/PrivateMediaImage';
import type { TryOnAvatar, TryOnDisplayItem, TryOnResponseData } from '@/types/tryons';
import { generateUUIDv4 } from '@/lib/uuid';
import { CheckIcon, CloseIcon } from '@/components/ui/icons';
import { attributeLabel } from '@/lib/preferenceLabels';
import { initialPresetId, rememberPresetId } from '@/lib/tryonAvatar';

type LayerChoice = 'auto' | 'outerwear' | 'top';

const SLOT_NAMES: Record<string, string> = {
  top: 'Áo trong',
  bottom: 'Quần / Chân váy',
  dress: 'Đầm / Váy liền',
  footwear: 'Giày / Dép',
  outerwear: 'Áo khoác',
  accessory: 'Phụ kiện',
};

export interface TryOnModalProps {
  isOpen: boolean;
  outfitId: string;
  items: TryOnDisplayItem[];
  isBookmarked: boolean;
  isWorn?: boolean;
  onBookmarkChange: (outfitId: string, isBookmarked: boolean) => void;
  onWornChange?: (outfitId: string, isWorn: boolean, timesWorn?: number, wornAt?: string) => void;
  onClose: () => void;
}

export function TryOnModal({
  isOpen,
  outfitId,
  items,
  isBookmarked,
  isWorn = false,
  onBookmarkChange,
  onWornChange,
  onClose,
}: TryOnModalProps) {
  const [previousOutfitId, setPreviousOutfitId] = useState(outfitId);
  const [result, setResult] = useState<TryOnResponseData | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previousIsBookmarked, setPreviousIsBookmarked] = useState(isBookmarked);
  const [saved, setSaved] = useState(isBookmarked);
  const [isSaving, setIsSaving] = useState(false);
  const [previousIsWorn, setPreviousIsWorn] = useState(isWorn);
  const [worn, setWorn] = useState(isWorn);
  const [isRecordingWorn, setIsRecordingWorn] = useState(false);

  // Avatar state
  const [avatars, setAvatars] = useState<TryOnAvatar[]>([]);
  const [selectedAvatarId, setSelectedAvatarId] = useState<string>(() => initialPresetId(items));
  const [showOriginalAvatar, setShowOriginalAvatar] = useState<boolean>(false);

  // Outerwear vs inner top. 'auto' sends every item: a provider that renders layers wears
  // both, one that renders a single upper garment picks the outerwear. An explicit choice
  // is only offered when the render did not include both layers.
  const hasTop = items.some((i) => i.slot === 'top');
  const hasOuterwear = items.some((i) => i.slot === 'outerwear');
  const hasBothTops = hasTop && hasOuterwear;
  const [selectedTopSlot, setSelectedTopSlot] = useState<LayerChoice>('auto');

  // Avatar upload sub-dialog
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadName, setUploadName] = useState('');
  const [consentChecked, setConsentChecked] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef<number>(0);
  const wearIdempotencyKeyRef = useRef<string>('');
  const itemsRef = useRef<TryOnDisplayItem[]>(items);
  const hasBothTopsRef = useRef<boolean>(hasBothTops);
  const selectedAvatarIdRef = useRef<string>(selectedAvatarId);
  const selectedTopSlotRef = useRef<LayerChoice>(selectedTopSlot);
  const uploadInputId = useId();

  useEffect(() => {
    itemsRef.current = items;
    hasBothTopsRef.current = hasBothTops;
    selectedAvatarIdRef.current = selectedAvatarId;
    selectedTopSlotRef.current = selectedTopSlot;
  }, [hasBothTops, items, selectedAvatarId, selectedTopSlot]);

  // Load avatar presets and personal avatars
  const fetchAvatars = useCallback(async () => {
    try {
      const data = await listTryOnAvatars();
      if (Array.isArray(data) && data.length > 0) {
        setAvatars(data);
      }
    } catch {
      // Graceful fallback to default preset list if endpoint is offline
      setAvatars([
        {
          id: 'preset-male',
          name: 'Nam mẫu (Chuẩn)',
          is_preset: true,
          preset_gender: 'male',
          is_default: true,
          image_url: '/api/v1/tryons/presets/male',
          created_at: '2026-01-01T00:00:00Z',
        },
        {
          id: 'preset-female',
          name: 'Nữ mẫu (Chuẩn)',
          is_preset: true,
          preset_gender: 'female',
          is_default: false,
          image_url: '/api/v1/tryons/presets/female',
          created_at: '2026-01-01T00:00:00Z',
        },
      ]);
    }
  }, []);

  const generate = useCallback(
    async (
      avatarIdToUse?: string,
      topSlotToUse?: LayerChoice,
      forceRefresh = false
    ) => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      const controller = new AbortController();
      abortControllerRef.current = controller;

      requestIdRef.current += 1;
      const currentRequestId = requestIdRef.current;

      const activeAvatar = avatarIdToUse ?? selectedAvatarIdRef.current;
      const activeTopSlot = topSlotToUse ?? selectedTopSlotRef.current;
      const currentItems = itemsRef.current;
      const bothTopsPresent = hasBothTopsRef.current;

      // Filter items if layering choice is present
      const relevantItemIds = currentItems
        .filter((item) => {
          if (bothTopsPresent && activeTopSlot !== 'auto') {
            if (activeTopSlot === 'outerwear' && item.slot === 'top') return false;
            if (activeTopSlot === 'top' && item.slot === 'outerwear') return false;
          }
          return true;
        })
        .map((i) => i.id);

      setIsGenerating(true);
      setError(null);
      setShowOriginalAvatar(false);

      try {
        const res = await createTryOn(outfitId, {
          signal: controller.signal,
          avatarId: activeAvatar,
          itemIds: relevantItemIds,
          ...(forceRefresh ? { forceRefresh: true } : {}),
        });
        if (requestIdRef.current === currentRequestId) {
          setResult(res);
        }
      } catch (requestError) {
        if (
          (requestError instanceof DOMException || requestError instanceof Error) &&
          requestError.name === 'AbortError'
        ) {
          return;
        }
        if (requestIdRef.current === currentRequestId) {
          setError(
            requestError instanceof ApiError
              ? requestError.message
              : 'Không thể tạo ảnh minh họa lúc này. Vui lòng thử lại.'
          );
        }
      } finally {
        if (requestIdRef.current === currentRequestId) {
          setIsGenerating(false);
        }
      }
    },
    [outfitId]
  );

  if (outfitId !== previousOutfitId) {
    setPreviousOutfitId(outfitId);
    setResult(null);
    setError(null);
    setShowOriginalAvatar(false);
    setSelectedTopSlot('auto');
  }

  if (isBookmarked !== previousIsBookmarked) {
    setPreviousIsBookmarked(isBookmarked);
    setSaved(isBookmarked);
  }

  if (isWorn !== previousIsWorn) {
    setPreviousIsWorn(isWorn);
    setWorn(isWorn);
  }

  useEffect(() => {
    if (!isOpen) {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
      return;
    }
    // Both start in a task, not in the effect body, so their state updates
    // never run synchronously inside the effect.
    const generationTask = window.setTimeout(() => {
      void fetchAvatars();
      void generate();
    }, 0);
    return () => {
      window.clearTimeout(generationTask);
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
    };
  }, [fetchAvatars, generate, isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen, onClose]);

  const toggleBookmark = async () => {
    if (isSaving) return;
    const nextSaved = !saved;
    setIsSaving(true);
    setError(null);
    try {
      await setOutfitBookmark(outfitId, nextSaved);
      setSaved(nextSaved);
      onBookmarkChange(outfitId, nextSaved);
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : 'Không thể cập nhật trạng thái lưu. Vui lòng thử lại.'
      );
    } finally {
      setIsSaving(false);
    }
  };

  const handleRecordWorn = async () => {
    if (isRecordingWorn || worn) return;
    if (!wearIdempotencyKeyRef.current) {
      wearIdempotencyKeyRef.current = generateUUIDv4();
    }
    setIsRecordingWorn(true);
    setError(null);
    try {
      const res = await recordOutfitWorn(outfitId, {
        idempotency_key: wearIdempotencyKeyRef.current,
      });
      wearIdempotencyKeyRef.current = generateUUIDv4();
      setWorn(true);
      onWornChange?.(outfitId, true, res.times_worn, res.worn_at);
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : 'Không thể ghi nhận trang phục đã mặc.'
      );
    } finally {
      setIsRecordingWorn(false);
    }
  };

  const handleSelectAvatar = (avatarId: string) => {
    setSelectedAvatarId(avatarId);
    rememberPresetId(avatarId);
    void generate(avatarId);
  };

  const handleDeleteAvatar = async (avatarId: string, event: React.MouseEvent) => {
    event.stopPropagation();
    try {
      await deleteTryOnAvatar(avatarId);
      setAvatars((prev) => prev.filter((a) => a.id !== avatarId));
      if (selectedAvatarId === avatarId) {
        const fallbackPreset = initialPresetId(items);
        setSelectedAvatarId(fallbackPreset);
        void generate(fallbackPreset);
      }
    } catch (delError) {
      setError(delError instanceof ApiError ? delError.message : 'Không thể xóa ảnh đại diện.');
    }
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile) {
      setUploadError('Vui lòng chọn một tệp ảnh.');
      return;
    }
    if (!consentChecked) {
      setUploadError('Vui lòng đồng ý điều khoản bảo mật ảnh trước khi tải lên.');
      return;
    }
    setIsUploading(true);
    setUploadError(null);
    try {
      const newAvatar = await uploadTryOnAvatar(uploadFile, {
        name: uploadName.trim() || undefined,
        consent: true,
      });
      setAvatars((prev) => [...prev, newAvatar]);
      setSelectedAvatarId(newAvatar.id);
      setIsUploadOpen(false);
      setUploadFile(null);
      setUploadName('');
      setConsentChecked(false);
      void generate(newAvatar.id);
    } catch (err) {
      setUploadError(
        err instanceof ApiError ? err.message : 'Tải lên không thành công. Vui lòng thử lại.'
      );
    } finally {
      setIsUploading(false);
    }
  };

  if (!isOpen) return null;

  const currentAvatar = avatars.find((a) => a.id === selectedAvatarId);

  const renderLabel =
    result?.render_kind === 'virtual_tryon'
      ? 'Ảnh mặc thử AI'
      : result?.render_kind === 'moodboard'
      ? 'Moodboard dự phòng'
      : 'Ảnh minh họa AI';

  // Partition outfit items. A virtual try-on reports which items it actually rendered;
  // otherwise fall back to the slot rule (body garments worn, footwear and accessories beside).
  const wornIds =
    result?.render_kind === 'virtual_tryon' && result.rendered_item_ids && result.rendered_item_ids.length > 0
      ? new Set(result.rendered_item_ids)
      : null;
  const slotRendered = (slot: string) => items.some((i) => i.slot === slot && wornIds?.has(i.id));
  const bothLayersWorn = wornIds !== null && slotRendered('top') && slotRendered('outerwear');
  const showLayerChoice = hasBothTops && !bothLayersWorn;
  const activeTopSlot: 'outerwear' | 'top' =
    wornIds !== null && slotRendered('top') && !slotRendered('outerwear')
      ? 'top'
      : wornIds !== null && slotRendered('outerwear')
      ? 'outerwear'
      : selectedTopSlot === 'top'
      ? 'top'
      : 'outerwear';
  const isUpperLayer = (slot: string) => slot === 'top' || slot === 'outerwear';
  const garmentItems = wornIds
    ? items.filter((i) => wornIds.has(i.id) || (showLayerChoice && isUpperLayer(i.slot)))
    : items.filter((i) => ['top', 'bottom', 'dress', 'outerwear'].includes(i.slot));
  const garmentIds = new Set(garmentItems.map((i) => i.id));
  const coordinateItems = items.filter((i) => !garmentIds.has(i.id));

  const modalContent = (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-[#1A1918]/65 px-0 backdrop-blur-sm sm:items-center sm:px-5"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label="Xem trước bộ trang phục"
        className="max-h-[94dvh] w-full max-w-5xl overflow-y-auto rounded-t-[2rem] bg-[#E8E5DE] p-1.5 shadow-[0_24px_80px_rgba(42,34,29,0.28)] sm:rounded-[2rem]"
      >
        <div className="flex flex-col rounded-t-[calc(2rem-0.375rem)] bg-[#FBFBF9] p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.8)] sm:rounded-[calc(2rem-0.375rem)] sm:p-6">
          {/* Header */}
          <header className="flex items-start justify-between gap-5 pb-4">
            <div className="max-w-xl">
              <div className="flex items-center gap-2.5">
                <h2 className="display text-2xl text-ink sm:text-3xl">Mặc thử</h2>
              </div>
              <p className="mt-1 text-sm leading-relaxed text-[#5C564E]">
                Xem bộ đồ trên người mẫu hoặc ảnh toàn thân của bạn. Ảnh chỉ để hình dung, không mô phỏng chính xác kích thước hoặc độ vừa vặn.
              </p>
            </div>
            <button
              ref={closeButtonRef}
              type="button"
              onClick={onClose}
              className="shrink-0 rounded-full bg-[#F1EEE8] px-4 py-2 text-xs font-semibold text-[#1A1918] transition duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:bg-[#E2DDD3] active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#9C5234]"
            >
              Đóng
            </button>
          </header>

          {/* Avatar Selector Strip: below the result on phones, above it from md up */}
          <div className="order-2 mt-4 rounded-2xl bg-[#F6F4EE] p-3 border border-[#E8E4DA] md:order-none md:mt-0 md:mb-4">
            <div className="flex items-center justify-between gap-2 mb-2">
              <span className="text-sm font-semibold text-ink">Người mẫu</span>
              <button
                type="button"
                onClick={() => setIsUploadOpen(!isUploadOpen)}
                className="-my-1.5 inline-flex min-h-8 items-center text-xs font-medium text-[#9C5234] hover:underline"
              >
                {isUploadOpen ? 'Đóng tải ảnh' : '+ Tải ảnh toàn thân của bạn'}
              </button>
            </div>

            {/* Upload Drawer */}
            {isUploadOpen && (
              <form
                onSubmit={handleUploadSubmit}
                className="mb-3 rounded-xl bg-white p-3.5 border border-[#E0DACE] shadow-sm space-y-3"
              >
                <div className="flex flex-col sm:flex-row gap-3">
                  <div className="flex-1">
                    <label htmlFor={uploadInputId} className="block text-xs font-medium text-[#5C564E] mb-1">
                      Ảnh toàn thân (PNG/JPG/WEBP, &lt; 10MB)
                    </label>
                    <input
                      id={uploadInputId}
                      ref={fileInputRef}
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                      className="block w-full text-xs text-[#5C564E] file:mr-3 file:py-1.5 file:px-3 file:rounded-full file:border-0 file:text-xs file:font-semibold file:bg-[#F1EEE8] file:text-[#1A1918] hover:file:bg-[#E2DDD3]"
                    />
                  </div>
                  <div className="w-full sm:w-48">
                    <label className="block text-xs font-medium text-[#5C564E] mb-1">
                      Tên gợi nhớ (tùy chọn)
                    </label>
                    <input
                      type="text"
                      placeholder="Ảnh của tôi"
                      value={uploadName}
                      onChange={(e) => setUploadName(e.target.value)}
                      className="w-full rounded-lg border border-[#D5CFC4] px-2.5 py-1.5 text-xs text-[#1A1918] focus:border-[#9C5234] focus:outline-none"
                    />
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    id="consent_checkbox"
                    checked={consentChecked}
                    onChange={(e) => setConsentChecked(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-[#C8C2B7] text-[#9C5234] focus:ring-[#9C5234]"
                  />
                  <label htmlFor="consent_checkbox" className="text-xs text-[#736E65]">
                    Tôi đồng ý gửi ảnh này tới dịch vụ xử lý ảnh bên ngoài để tạo ảnh mặc thử. Ảnh được lưu riêng tư trong tài khoản và tôi có thể xóa bất cứ lúc nào.{' '}
                    <a
                      href="/privacy"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-semibold text-[#9C5234] underline underline-offset-2"
                    >
                      Xem quyền riêng tư
                    </a>
                  </label>
                </div>
                {uploadError && <p className="text-xs text-rose-700">{uploadError}</p>}
                <div className="flex justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => setIsUploadOpen(false)}
                    className="rounded-full px-3 py-1.5 text-xs font-semibold text-[#5C564E] hover:bg-[#F1EEE8]"
                  >
                    Hủy
                  </button>
                  <button
                    type="submit"
                    disabled={isUploading}
                    className="rounded-full bg-[#1A1918] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#302B27] disabled:opacity-50"
                  >
                    {isUploading ? 'Đang tải lên…' : 'Lưu và mặc thử'}
                  </button>
                </div>
              </form>
            )}

            {/* Horizontal Avatars List */}
            <div className="flex items-center gap-2.5 overflow-x-auto pb-1">
              {avatars.map((avatar) => {
                const isSelected = avatar.id === selectedAvatarId;
                return (
                  <button
                    key={avatar.id}
                    type="button"
                    onClick={() => handleSelectAvatar(avatar.id)}
                    className={`relative flex items-center gap-2 rounded-xl px-3 py-1.5 text-xs font-medium transition duration-200 shrink-0 ${
                      isSelected
                        ? 'bg-[#1A1918] text-white shadow-sm ring-2 ring-[#9C5234]/40'
                        : 'bg-white text-[#4A453E] border border-[#DDD8CD] hover:border-[#B5AEA1]'
                    }`}
                  >
                    <span>{avatar.name}</span>
                    {!avatar.is_preset && (
                      <span
                        role="button"
                        title="Xóa ảnh này"
                        aria-label={`Xóa ảnh ${avatar.name}`}
                        onClick={(e) => handleDeleteAvatar(avatar.id, e)}
                        className="ml-1 inline-flex opacity-60 hover:opacity-100 hover:text-rose-400"
                      >
                        <CloseIcon size={12} />
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Main Content Grid */}
          <div className="order-1 grid grid-cols-1 gap-5 md:order-none md:grid-cols-[minmax(0,1.35fr)_minmax(17rem,0.65fr)]">
            {/* Left: Try-On Image Canvas */}
            <div className="min-h-[26rem] overflow-hidden rounded-[1.5rem] bg-[#EEEAE2] p-1.5 flex flex-col">
              {/* Compare toggle bar */}
              {result && !isGenerating && currentAvatar && result.render_kind === 'virtual_tryon' && (
                <div className="mb-1.5 flex items-center px-2 pt-1">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setShowOriginalAvatar(false)}
                      className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                        !showOriginalAvatar
                          ? 'bg-[#1A1918] text-white'
                          : 'bg-white/70 text-[#5C564E] hover:bg-white'
                      }`}
                    >
                      Sau khi mặc
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowOriginalAvatar(true)}
                      className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                        showOriginalAvatar
                          ? 'bg-[#1A1918] text-white'
                          : 'bg-white/70 text-[#5C564E] hover:bg-white'
                      }`}
                    >
                      Trước khi mặc
                    </button>
                  </div>
                </div>
              )}

              <div className="flex flex-1 min-h-[24rem] items-center justify-center overflow-hidden rounded-[calc(1.5rem-0.375rem)] bg-[#F5F2EC] relative">
                {isGenerating && (
                  <div role="status" className="w-full space-y-4 px-8 text-center max-w-sm">
                    <div className="mx-auto aspect-[3/4] w-full max-w-xs animate-pulse rounded-2xl bg-[#DDD7CD]" />
                    <p className="text-sm font-medium text-[#5C564E]">Đang tạo ảnh, thường mất 10–30 giây…</p>
                  </div>
                )}

                {!isGenerating && result && !showOriginalAvatar && (
                  <div className="relative w-full h-full flex flex-col items-center justify-center p-2">
                    <PrivateMediaImage
                      source={result.image_url}
                      alt={`${renderLabel} cho bộ trang phục`}
                      className="max-h-[64dvh] w-full object-contain rounded-xl"
                    />
                    {result.fallback_used && (
                      <div className="mt-2 max-w-md text-center rounded-xl bg-amber-50 p-2 text-xs text-amber-800 border border-amber-200">
                        Chưa tạo được ảnh mặc thử lúc này, nên đang hiển thị bảng phối để bạn xem tổng thể bộ đồ.
                      </div>
                    )}
                  </div>
                )}

                {!isGenerating && showOriginalAvatar && currentAvatar && (
                  <div className="relative w-full h-full flex flex-col items-center justify-center p-2">
                    <PrivateMediaImage
                      source={currentAvatar.image_url}
                      alt={`Ảnh mẫu gốc ${currentAvatar.name}`}
                      className="max-h-[64dvh] w-full object-contain rounded-xl"
                    />
                    <span className="mt-2 text-xs text-[#736E65]">Trước khi mặc thử</span>
                  </div>
                )}

                {!isGenerating && !result && error && (
                  <div className="max-w-md px-8 py-14 text-center">
                    <p role="alert" className="text-sm leading-relaxed text-rose-800">{error}</p>
                    <button
                      type="button"
                      onClick={() => void generate(undefined, undefined, true)}
                      className="mt-5 rounded-full bg-[#1A1918] px-5 py-2.5 text-sm font-semibold text-[#FBFBF9] transition duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:bg-[#302B27] active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#9C5234]"
                    >
                      Thử tạo lại
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* Right: Outfit Items and Actions */}
            <aside className="flex flex-col rounded-[1.5rem] bg-white px-5 pb-5 pt-4 shadow-[0_14px_42px_rgba(85,68,55,0.08)]">
              {result && (
                <div className="mb-3 flex items-center justify-between gap-3">
                  <span className="text-sm font-semibold text-[#9C5234]">
                    {renderLabel}
                  </span>
                </div>
              )}

              {/* Layering choice when the render shows only one of top and outerwear */}
              {showLayerChoice && (
                <div className="mb-3 rounded-xl bg-[#F7F5F0] p-2.5 border border-[#E5DFD3]">
                  <p className="text-xs font-semibold text-[#1A1918] mb-1.5">
                    Bộ đồ có cả áo khoác và áo trong:
                  </p>
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedTopSlot('outerwear');
                        void generate(selectedAvatarId, 'outerwear');
                      }}
                      className={`rounded-lg py-1 px-2 text-xs font-semibold transition ${
                        activeTopSlot === 'outerwear'
                          ? 'bg-[#1A1918] text-white'
                          : 'bg-white text-[#5C564E] hover:bg-[#EFECE5]'
                      }`}
                    >
                      Ướm áo khoác ngoài
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedTopSlot('top');
                        void generate(selectedAvatarId, 'top');
                      }}
                      className={`rounded-lg py-1 px-2 text-xs font-semibold transition ${
                        activeTopSlot === 'top'
                          ? 'bg-[#1A1918] text-white'
                          : 'bg-white text-[#5C564E] hover:bg-[#EFECE5]'
                      }`}
                    >
                      Ướm áo trong
                    </button>
                  </div>
                </div>
              )}

              {/* Inpainted Garments */}
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[#736E65]">
                Trang phục ướm trên người
              </h3>
              <div className="mt-2 space-y-2">
                {garmentItems.map((item) => {
                  const isLayeredUpperItem = showLayerChoice && isUpperLayer(item.slot);
                  const isActiveUpperLayer = isLayeredUpperItem && item.slot === activeTopSlot;
                  return (
                    <div
                      key={item.id}
                      className={`grid grid-cols-[2.75rem_1fr] items-center gap-3 rounded-2xl p-2 ${
                        isLayeredUpperItem && !isActiveUpperLayer
                          ? 'bg-[#F7F5F1]/60 opacity-75'
                          : 'bg-[#F7F5F1]'
                      }`}
                    >
                      <div className="h-11 w-11 overflow-hidden rounded-xl bg-[#E8E5DE]">
                        {item.imageUrl && (
                          <PrivateMediaImage
                            source={item.imageUrl}
                            alt={`Ảnh ${item.name}`}
                            className="h-full w-full object-cover"
                          />
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center justify-between gap-1.5">
                          <p className="truncate text-xs font-medium text-[#1A1918]">{item.name}</p>
                          {isLayeredUpperItem && (
                            <span
                              className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                                isActiveUpperLayer
                                  ? 'bg-[#1A1918] text-white'
                                  : 'bg-[#EBE6DC] text-[#5C564E]'
                              }`}
                            >
                              {isActiveUpperLayer ? 'Đang ướm' : 'Bấm chọn ở trên để ướm'}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-[11px] text-[#736E65]">
                          {SLOT_NAMES[item.slot] ?? item.slot}
                          {attributeLabel(item.primaryColor) ? `, ${attributeLabel(item.primaryColor).toLowerCase()}` : ''}
                        </p>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Coordinate Items (Footwear & Accessories) */}
              {coordinateItems.length > 0 && (
                <div className="mt-3.5 pt-3 border-t border-[#EFECE6]">
                  <div className="flex items-center justify-between mb-1.5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[#736E65]">
                      Phối kèm (không hiện trên ảnh)
                    </h3>
                    <span className="text-[10px] text-[#9C5234] font-medium bg-[#F9F4F0] px-2 py-0.5 rounded-full">
                      Phối cùng bộ
                    </span>
                  </div>
                  <div className="space-y-2">
                    {coordinateItems.map((item) => (
                      <div
                        key={item.id}
                        className="grid grid-cols-[2.75rem_1fr] items-center gap-3 rounded-2xl bg-[#FDFBF7] border border-[#EBE6DC] p-2"
                      >
                        <div className="h-11 w-11 overflow-hidden rounded-xl bg-[#E8E5DE]">
                          {item.imageUrl && (
                            <PrivateMediaImage
                              source={item.imageUrl}
                              alt={`Ảnh ${item.name}`}
                              className="h-full w-full object-cover"
                            />
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="truncate text-xs font-medium text-[#1A1918]">{item.name}</p>
                          <p className="mt-0.5 text-[11px] text-[#736E65]">
                            {SLOT_NAMES[item.slot] ?? item.slot}
                            {attributeLabel(item.primaryColor) ? `, ${attributeLabel(item.primaryColor).toLowerCase()}` : ''}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {error && result && (
                <p role="alert" className="mt-3 text-xs leading-relaxed text-rose-800">
                  {error}
                </p>
              )}

              {/* Action Buttons */}
              <div className="mt-auto grid grid-cols-1 gap-2 pt-4">
                <button
                  type="button"
                  onClick={() => void generate(undefined, undefined, true)}
                  disabled={isGenerating}
                  aria-label="Tạo lại ảnh minh họa"
                  className="rounded-full bg-[#1A1918] px-4 py-2.5 text-xs font-semibold text-[#FBFBF9] transition duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:bg-[#302B27] active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#9C5234]"
                >
                  {isGenerating ? 'Đang tạo...' : 'Mặc thử lại'}
                </button>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => void toggleBookmark()}
                    disabled={isSaving}
                    aria-label={saved ? 'Bỏ lưu bộ đồ' : 'Lưu bộ đồ'}
                    aria-pressed={saved}
                    className="rounded-full bg-[#EEEAE2] px-3 py-2 text-xs font-semibold text-[#1A1918] transition duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:bg-[#E2DDD3] active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#9C5234]"
                  >
                    {isSaving ? '...' : saved ? <span className="inline-flex items-center gap-1"><CheckIcon size={13} /> Đã lưu</span> : 'Lưu bộ đồ'}
                  </button>

                  <button
                    type="button"
                    onClick={() => void handleRecordWorn()}
                    disabled={isRecordingWorn || worn}
                    className={`rounded-full px-3 py-2 text-xs font-semibold transition duration-300 active:scale-[0.98] disabled:cursor-not-allowed ${
                      worn
                        ? 'bg-[#E3EFE3] text-[#2D5A27]'
                        : 'bg-[#EEEAE2] text-[#1A1918] hover:bg-[#E2DDD3]'
                    }`}
                  >
                    {isRecordingWorn ? '...' : worn ? <span className="inline-flex items-center gap-1"><CheckIcon size={13} /> Mặc hôm nay</span> : 'Mặc hôm nay'}
                  </button>
                </div>
              </div>
            </aside>
          </div>
        </div>
      </section>
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(modalContent, document.body) : modalContent;
}
