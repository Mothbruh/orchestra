-- Side-by-side diffs with a file panel. Opened by the Herdr review step
-- (`nvim -c "DiffviewOpen origin/<base>...HEAD"`); also usable by hand.
return {
  'sindrets/diffview.nvim',
  cmd = { 'DiffviewOpen', 'DiffviewFileHistory', 'DiffviewClose' },
  keys = {
    { '<leader>gd', '<cmd>DiffviewOpen<CR>', desc = 'Diff: working tree' },
    { '<leader>gq', '<cmd>DiffviewClose<CR>', desc = 'Diff: close' },
  },
  opts = {
    enhanced_diff_hl = true,
    view = { default = { layout = 'diff2_horizontal' } },
    file_panel = { win_config = { position = 'left', width = 40 } },
  },
}
