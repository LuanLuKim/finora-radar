// Only the server's public verdict and reasons belong in the approval screen.
export function decisionReview(review, esc, owner = false) {
  if (!review) return '';
  const labels = {
    pass: 'Chưa thấy mâu thuẫn trong diễn giải',
    review: 'Cần đối chiếu thêm',
    block: 'Diễn giải có điểm chưa khớp',
    unavailable: 'Chưa kiểm tra được diễn giải',
  };
  const verdict = Object.hasOwn(labels, review.verdict) ? review.verdict : 'unavailable';
  const tone = review.blocking ? 'blocked' : verdict === 'pass' ? 'clear' : 'notice';
  const reasons = Array.isArray(review.reasons) ? review.reasons.filter(reason => typeof reason === 'string' && reason.trim()) : [];
  const guidance = review.blocking
    ? owner ? 'Tạm dừng ký. Yêu cầu kế toán xem lại chứng từ và lập đề xuất mới.'
      : 'Tạm dừng ký và bàn giao. Xem lại chứng từ rồi lập lại đề xuất.'
    : verdict === 'pass' ? 'AI chỉ kiểm tra diễn giải. Kết quả này không thay thế chữ ký và không kích hoạt giao dịch.'
      : 'Đối chiếu với chứng từ gốc trước khi quyết định.';
  return `<aside class="decision-review ${tone}" aria-label="Kiểm tra diễn giải">
    <small>Kiểm tra đầu ra AI · ${review.mode === 'audit' ? 'Chỉ tham khảo' : 'Bắt buộc trước khi ký'}</small>
    <b>${labels[verdict]}</b>
    ${reasons.length ? `<ul>${reasons.map(reason => `<li>${esc(reason)}</li>`).join('')}</ul>` : ''}
    <span>${guidance}</span>
  </aside>`;
}
