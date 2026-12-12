// 访客选择观看后才加载播放器；普通链接保留无脚本及新窗口打开方式。
const film = document.querySelector(".collection-film[data-video-id]");
if (film) {
  film.addEventListener("click", (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const id = film.dataset.videoId;
    if (!/^[A-Za-z0-9_-]{11}$/.test(id) || film.href !== `https://www.youtube.com/watch?v=${id}`) return;
    const player = document.createElement("iframe");
    player.className = "collection-player";
    player.title = film.textContent.trim();
    player.allow = "encrypted-media; picture-in-picture; fullscreen";
    player.allowFullscreen = true;
    player.referrerPolicy = "strict-origin-when-cross-origin";
    player.src = `https://www.youtube-nocookie.com/embed/${id}`;
    event.preventDefault();
    film.replaceWith(player);
    player.focus();
  });
}
