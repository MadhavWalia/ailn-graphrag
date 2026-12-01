// Scene 1, the problem (LDR-0066; 20 s). A wall of help articles (the real count), a question,
// and its answer spread across three of them, far apart (the real sources' titles). The picture
// is kit.wall: the next scene starts on this one's last frame.
// Beats (caption per beat, from the storyboard): wall 0-6 s; question 6-12 s; pieces 12-20 s.
demo.scene({
  frames: motion.s(20),
  setup(stage, data) {
    kit.wall.setup.call(this, stage, data);
  },
  render(f) {
    kit.wall.render.call(this, f);
  },
});
