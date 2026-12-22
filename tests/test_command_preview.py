import unittest

from yaver_linux.presentation import command_preview_allowed, message_display_blocks, message_html


class CommandPreviewTests(unittest.TestCase):
    def test_secret_material_is_not_rendered(self):
        for command in (
            'tool --password UI_TEST_ONLY',
            'tool --api-key=UI_TEST_ONLY',
            'curl -u alice:UI_TEST_ONLY https://example.test',
            "curl -H 'X-API-Key: UI_TEST_ONLY' https://example.test",
            'tool https://alice:UI_TEST_ONLY@example.test',
            'tool https://example.test/?token=UI_TEST_ONLY',
            'SERVICE_TOKEN=UI_TEST_ONLY tool',
        ):
            with self.subTest(command=command):
                self.assertFalse(command_preview_allowed(command))
                self.assertNotIn('UI_TEST_ONLY', message_html(f'```sh\n{command}\n```'))

    def test_public_commands_retain_exact_spacing_and_quoting(self):
        commands = ('  printf "%s" "Merhaba"  ', 'journalctl -b | grep -F "girdi"')
        message = '\n\n'.join(f'```sh\n{command}\n```' for command in commands)
        blocks = [block['text'] for block in message_display_blocks(message, False) if block['code']]
        self.assertEqual(blocks, list(commands))
        self.assertTrue(all(command_preview_allowed(command) for command in commands))

    def test_copy_controls_do_not_reveal_hidden_source_appendix(self):
        message = (
            "Örnek.\n\n```sh\nuname -r\n```\n\nKaynaklar\n"
            "```sh\nexample https://example.test/source\n```"
        )
        visible = message_display_blocks(message, False)
        self.assertEqual([b['text'] for b in visible if b['code']], ['uname -r'])
        self.assertEqual(len([b for b in message_display_blocks(message, True) if b['code']]), 2)

    def test_setup_steps_expose_a_copy_control(self):
        from yaver_linux.audio.setup import SETUP_INSTRUCTIONS

        code = [block['text'] for block in message_display_blocks(SETUP_INSTRUCTIONS, False)
                if block['code']]
        # 2026-12-22: the installation prepares speech itself; one command is left instead of three.
        self.assertEqual([command.strip() for command in code], ["./kur.sh --bilesen ses"])
        self.assertTrue(all(command_preview_allowed(command) for command in code))
