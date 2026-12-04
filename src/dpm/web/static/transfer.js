// 가져오기: 고른 파일을 글자로 읽어 폼 값(content)에 넣고 바로 미리 보기를 요청한다.
// 서버는 파일 업로드(multipart)를 받지 않는다 (ADR 0007). 업무 로직은 없다.
"use strict";

document.addEventListener("change", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || input.id !== "import-file") return;
  const file = input.files && input.files[0];
  if (!file) return;
  const form = input.form;
  const reader = new FileReader();
  reader.onload = () => {
    form.elements.namedItem("content").value = String(reader.result);
    form.elements.namedItem("filename").value = file.name;
    if (window.htmx) window.htmx.trigger(form, "submit");
  };
  reader.readAsText(file, "utf-8");
});
