import os
import asyncio
import sqlite3
import logging
from datetime import datetime
from telethon import TelegramClient, events
from telethon.tl.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Get credentials from Railway Environment Variables
API_ID = int(os.environ['API_ID'])
API_HASH = os.environ['API_HASH'] 
BOT_TOKEN = os.environ['BOT_TOKEN']
SESSION_NAME = os.environ.get('SESSION_NAME', 'railway_auto_sender')
CHANNEL_USERNAME = os.environ.get('CHANNEL_USERNAME', '@your_channel')
ADMIN_ID = int(os.environ.get('ADMIN_ID', '123456789'))
BROADCAST_INTERVAL = int(os.environ.get('BROADCAST_INTERVAL', '600'))
DEFAULT_DELAY = int(os.environ.get('DEFAULT_DELAY', '2'))

# Database setup
class MessageDB:
    def __init__(self):
        self.conn = sqlite3.connect('/data/messages.db', check_same_thread=False)
        self.create_tables()
    
    def create_tables(self):
        cursor = self.conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                media_type TEXT,
                media_url TEXT,
                is_active INTEGER DEFAULT 1,
                delay_seconds INTEGER DEFAULT 2,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS target_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL UNIQUE,
                group_name TEXT,
                is_active INTEGER DEFAULT 1,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self.conn.commit()
        self.initialize_settings()
    
    def initialize_settings(self):
        cursor = self.conn.cursor()
        default_settings = [
            ('broadcast_delay', '2'),
            ('max_groups_per_hour', '50'),
            ('auto_start', '0'),
            ('language', 'id')
        ]
        
        for key, value in default_settings:
            cursor.execute('''
                INSERT OR IGNORE INTO settings (key, value) 
                VALUES (?, ?)
            ''', (key, value))
        self.conn.commit()
    
    def get_setting(self, key, default=None):
        cursor = self.conn.cursor()
        cursor.execute('SELECT value FROM settings WHERE key = ?', (key,))
        result = cursor.fetchone()
        return result[0] if result else default
    
    def update_setting(self, key, value):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO settings (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
        ''', (key, value))
        self.conn.commit()
    
    def add_message(self, content, media_type=None, media_url=None, delay_seconds=2):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO messages (content, media_type, media_url, delay_seconds)
            VALUES (?, ?, ?, ?)
        ''', (content, media_type, media_url, delay_seconds))
        self.conn.commit()
        return cursor.lastrowid
    
    def get_messages(self):
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM messages WHERE is_active = 1 ORDER BY created_at DESC')
        return cursor.fetchall()
    
    def get_message(self, message_id):
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM messages WHERE id = ?', (message_id,))
        return cursor.fetchone()
    
    def update_message(self, message_id, content=None, delay_seconds=None):
        cursor = self.conn.cursor()
        if content and delay_seconds:
            cursor.execute('''
                UPDATE messages SET content = ?, delay_seconds = ? WHERE id = ?
            ''', (content, delay_seconds, message_id))
        elif content:
            cursor.execute('UPDATE messages SET content = ? WHERE id = ?', (content, message_id))
        elif delay_seconds:
            cursor.execute('UPDATE messages SET delay_seconds = ? WHERE id = ?', (delay_seconds, message_id))
        self.conn.commit()
    
    def delete_message(self, message_id):
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM messages WHERE id = ?', (message_id,))
        self.conn.commit()
    
    def add_target_group(self, group_id, group_name):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO target_groups (group_id, group_name, is_active)
            VALUES (?, ?, 1)
        ''', (group_id, group_name))
        self.conn.commit()
    
    def get_target_groups(self):
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM target_groups WHERE is_active = 1 ORDER BY added_at DESC')
        return cursor.fetchall()
    
    def get_target_group(self, group_id):
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM target_groups WHERE group_id = ?', (group_id,))
        return cursor.fetchone()
    
    def remove_target_group(self, group_id):
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM target_groups WHERE group_id = ?', (group_id,))
        self.conn.commit()
    
    def disable_target_group(self, group_id):
        cursor = self.conn.cursor()
        cursor.execute('UPDATE target_groups SET is_active = 0 WHERE group_id = ?', (group_id,))
        self.conn.commit()

db = MessageDB()

class TelegramAutoSender:
    def __init__(self):
        self.client = None
        self.is_running = False
        self.user_states = {}  # Untuk handle multi-step commands
        
    async def initialize(self):
        try:
            logger.info("🔧 Initializing Telegram Client...")
            self.client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
            await self.client.start(bot_token=BOT_TOKEN)
            logger.info("✅ Bot started successfully!")
            
            # Register event handlers
            self.register_handlers()
            
            # Send startup message to admin
            await self.client.send_message(ADMIN_ID, f"🤖 Advanced Bot Started!\n⏰ {datetime.now()}")
            
            # Auto start if setting enabled
            if db.get_setting('auto_start') == '1':
                self.is_running = True
                asyncio.create_task(self.broadcast_loop())
                await self.client.send_message(ADMIN_ID, "🔄 Auto Broadcast Started!")
            
        except Exception as e:
            logger.error(f"❌ Failed to initialize bot: {e}")
            raise
    
    def get_main_menu(self):
        """Create main menu keyboard"""
        return ReplyKeyboardMarkup(
            [
                [KeyboardButton('📊 Status'), KeyboardButton('📝 Messages')],
                [KeyboardButton('👥 Groups'), KeyboardButton('⚙️ Settings')],
                [KeyboardButton('🔄 Start Broadcast'), KeyboardButton('🛑 Stop Broadcast')],
                [KeyboardButton('📋 Help'), KeyboardButton('📈 Statistics')]
            ],
            resize_keyboard=True
        )
    
    def get_messages_menu(self):
        """Create messages management menu"""
        return ReplyKeyboardMarkup(
            [
                [KeyboardButton('➕ Add Message'), KeyboardButton('📋 List Messages')],
                [KeyboardButton('✏️ Edit Message'), KeyboardButton('🗑️ Delete Message')],
                [KeyboardButton('🔙 Back to Main Menu')]
            ],
            resize_keyboard=True
        )
    
    def get_groups_menu(self):
        """Create groups management menu"""
        return ReplyKeyboardMarkup(
            [
                [KeyboardButton('➕ Add Group'), KeyboardButton('📋 List Groups')],
                [KeyboardButton('🗑️ Remove Group'), KeyboardButton('🔧 Group Settings')],
                [KeyboardButton('🔙 Back to Main Menu')]
            ],
            resize_keyboard=True
        )
    
    def get_settings_menu(self):
        """Create settings menu"""
        return ReplyKeyboardMarkup(
            [
                [KeyboardButton('⏰ Set Delay'), KeyboardButton('🚀 Auto Start')],
                [KeyboardButton('📊 Broadcast Interval'), KeyboardButton('🔧 Advanced')],
                [KeyboardButton('🔙 Back to Main Menu')]
            ],
            resize_keyboard=True
        )
    
    def register_handlers(self):
        @self.client.on(events.NewMessage(pattern='/start'))
        async def start_handler(event):
            user_id = event.sender_id
            if user_id != ADMIN_ID:
                await event.reply("❌ Unauthorized access!")
                return
                
            await event.reply('''
🤖 **ADVANCED AUTO SENDER BOT**

**Fitur Lengkap:**
✅ Broadcast 24/7
✅ Multi-group targeting  
✅ Delay settings
✅ Media support
✅ Real-time monitoring

**Gunakan menu di bawah atau ketik /help**
            ''', buttons=self.get_main_menu())
        
        @self.client.on(events.NewMessage(pattern='/help'))
        async def help_handler(event):
            if event.sender_id != ADMIN_ID:
                return
                
            help_text = '''
📖 **BOT COMMANDS MANUAL**

**🔄 Broadcast Control:**
/start_broadcast - Mulai broadcast
/stop_broadcast - Hentikan broadcast
/stats - Lihat statistik

**📝 Message Management:**
/add_message [text] - Tambah pesan
/list_messages - Lihat semua pesan
/edit_message [id] [new_text] - Edit pesan
/delete_message [id] - Hapus pesan

**👥 Group Management:**
/add_group - Tambah grup (kirim di grup)
/list_groups - Lihat semua grup
/remove_group [id] - Hapus grup

**⚙️ Settings:**
/set_delay [seconds] - Set delay antar grup
/set_interval [seconds] - Set interval broadcast
/auto_start [on/off] - Auto start bot

**Gunakan keyboard untuk kemudahan!**
            '''
            await event.reply(help_text, buttons=self.get_main_menu())
        
        # Handle button clicks
        @self.client.on(events.NewMessage)
        async def button_handler(event):
            if event.sender_id != ADMIN_ID:
                return
                
            text = event.message.text
            
            if text == '📊 Status':
                await self.show_status(event)
            elif text == '📝 Messages':
                await event.reply("📝 **Message Management**", buttons=self.get_messages_menu())
            elif text == '👥 Groups':
                await self.show_groups_list(event)
            elif text == '⚙️ Settings':
                await self.show_settings(event)
            elif text == '🔄 Start Broadcast':
                await self.start_broadcast_handler(event)
            elif text == '🛑 Stop Broadcast':
                await self.stop_broadcast_handler(event)
            elif text == '📋 Help':
                await help_handler(event)
            elif text == '📈 Statistics':
                await self.show_statistics(event)
            elif text == '🔙 Back to Main Menu':
                await event.reply("🏠 **Main Menu**", buttons=self.get_main_menu())
            
            # Messages submenu
            elif text == '➕ Add Message':
                self.user_states[event.sender_id] = 'waiting_for_message'
                await event.reply("📝 Kirim pesan yang ingin ditambahkan:", buttons=ReplyKeyboardRemove())
            elif text == '📋 List Messages':
                await self.show_messages_list(event)
            elif text == '✏️ Edit Message':
                self.user_states[event.sender_id] = 'waiting_edit_message_id'
                await event.reply("🆔 Masukkan ID pesan yang ingin diedit:")
            elif text == '🗑️ Delete Message':
                self.user_states[event.sender_id] = 'waiting_delete_message_id'
                await event.reply("🆔 Masukkan ID pesan yang ingin dihapus:")
            
            # Groups submenu
            elif text == '➕ Add Group':
                await event.reply("👥 Untuk menambah grup, kirim command /add_group di grup yang dituju")
            elif text == '🗑️ Remove Group':
                self.user_states[event.sender_id] = 'waiting_remove_group_id'
                await event.reply("🆔 Masukkan ID grup yang ingin dihapus:")
            elif text == '🔧 Group Settings':
                await self.show_group_settings(event)
            
            # Settings submenu
            elif text == '⏰ Set Delay':
                self.user_states[event.sender_id] = 'waiting_delay_value'
                current_delay = db.get_setting('broadcast_delay', '2')
                await event.reply(f"⏰ Delay saat ini: {current_delay} detik\nMasukkan delay baru (detik):")
            elif text == '🚀 Auto Start':
                current = db.get_setting('auto_start', '0')
                new_value = '1' if current == '0' else '0'
                db.update_setting('auto_start', new_value)
                status = "AKTIF" if new_value == '1' else "NON-AKTIF"
                await event.reply(f"✅ Auto Start diubah menjadi: {status}")
            elif text == '📊 Broadcast Interval':
                self.user_states[event.sender_id] = 'waiting_interval_value'
                current = db.get_setting('broadcast_interval', '600')
                await event.reply(f"🔄 Interval saat ini: {current} detik\nMasukkan interval baru (detik):")
            
            # Handle state-based responses
            elif event.sender_id in self.user_states:
                state = self.user_states[event.sender_id]
                
                if state == 'waiting_for_message':
                    message_id = db.add_message(text, delay_seconds=DEFAULT_DELAY)
                    del self.user_states[event.sender_id]
                    await event.reply(f"✅ Pesan berhasil ditambahkan (ID: {message_id})", buttons=self.get_main_menu())
                
                elif state == 'waiting_edit_message_id':
                    try:
                        msg_id = int(text)
                        message = db.get_message(msg_id)
                        if message:
                            self.user_states[event.sender_id] = f'waiting_edit_content_{msg_id}'
                            await event.reply(f"✏️ Editing Message ID {msg_id}\nKonten saat ini: {message[1]}\nKirim konten baru:")
                        else:
                            await event.reply("❌ ID pesan tidak ditemukan", buttons=self.get_main_menu())
                            del self.user_states[event.sender_id]
                    except ValueError:
                        await event.reply("❌ Masukkan ID yang valid", buttons=self.get_main_menu())
                        del self.user_states[event.sender_id]
                
                elif state.startswith('waiting_edit_content_'):
                    msg_id = int(state.split('_')[-1])
                    db.update_message(msg_id, content=text)
                    del self.user_states[event.sender_id]
                    await event.reply(f"✅ Pesan ID {msg_id} berhasil diupdate!", buttons=self.get_main_menu())
                
                elif state == 'waiting_delete_message_id':
                    try:
                        msg_id = int(text)
                        db.delete_message(msg_id)
                        del self.user_states[event.sender_id]
                        await event.reply(f"✅ Pesan ID {msg_id} dihapus!", buttons=self.get_main_menu())
                    except ValueError:
                        await event.reply("❌ Masukkan ID yang valid", buttons=self.get_main_menu())
                        del self.user_states[event.sender_id]
                
                elif state == 'waiting_remove_group_id':
                    try:
                        group_id = int(text)
                        db.remove_target_group(group_id)
                        del self.user_states[event.sender_id]
                        await event.reply(f"✅ Grup ID {group_id} dihapus!", buttons=self.get_main_menu())
                    except ValueError:
                        await event.reply("❌ Masukkan ID grup yang valid", buttons=self.get_main_menu())
                        del self.user_states[event.sender_id]
                
                elif state == 'waiting_delay_value':
                    try:
                        delay = int(text)
                        if 1 <= delay <= 60:
                            db.update_setting('broadcast_delay', str(delay))
                            del self.user_states[event.sender_id]
                            await event.reply(f"✅ Delay diubah menjadi {delay} detik!", buttons=self.get_main_menu())
                        else:
                            await event.reply("❌ Delay harus antara 1-60 detik")
                    except ValueError:
                        await event.reply("❌ Masukkan angka yang valid")
                
                elif state == 'waiting_interval_value':
                    try:
                        interval = int(text)
                        if 60 <= interval <= 3600:
                            db.update_setting('broadcast_interval', str(interval))
                            del self.user_states[event.sender_id]
                            await event.reply(f"✅ Interval diubah menjadi {interval} detik!", buttons=self.get_main_menu())
                        else:
                            await event.reply("❌ Interval harus antara 60-3600 detik")
                    except ValueError:
                        await event.reply("❌ Masukkan angka yang valid")
        
        # Command handlers
        @self.client.on(events.NewMessage(pattern='/add_group'))
        async def add_group_handler(event):
            if event.sender_id != ADMIN_ID:
                return
                
            try:
                if event.is_group or event.is_channel:
                    group_id = event.chat_id
                    group_name = event.chat.title
                    db.add_target_group(group_id, group_name)
                    await event.reply(f'✅ Grup "{group_name}" ditambahkan!\nID: `{group_id}`', buttons=self.get_main_menu())
                    logger.info(f"Group added: {group_name} ({group_id})")
                else:
                    await event.reply('❌ Command ini hanya bisa digunakan di grup/channel')
                    
            except Exception as e:
                await event.reply(f'❌ Error: {str(e)}')
    
    async def show_status(self, event):
        messages_count = len(db.get_messages())
        groups_count = len(db.get_target_groups())
        status = "🟢 RUNNING" if self.is_running else "🔴 STOPPED"
        delay = db.get_setting('broadcast_delay', '2')
        interval = db.get_setting('broadcast_interval', '600')
        auto_start = db.get_setting('auto_start', '0')
        
        status_text = f'''
📊 **BOT STATUS**

🔄 Broadcast: {status}
📝 Messages: {messages_count}
👥 Target Groups: {groups_count}
⏰ Delay: {delay} detik
🔄 Interval: {interval} detik
🚀 Auto Start: {'✅' if auto_start == '1' else '❌'}
⏲️ Waktu: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        '''
        await event.reply(status_text)
    
    async def show_messages_list(self, event):
        try:
            messages = db.get_messages()
            if not messages:
                await event.reply('📭 Tidak ada pesan tersimpan')
                return
            
            response = "📋 **DAFTAR PESAN:**\n\n"
            for msg in messages:
                msg_id, content, media_type, media_url, is_active, delay_seconds, created_at = msg
                response += f"🆔 **ID {msg_id}**\n"
                response += f"📝 {content[:80]}...\n"
                response += f"⏰ Delay: {delay_seconds}s\n"
                response += f"📅 {created_at}\n\n"
            
            await event.reply(response)
            
        except Exception as e:
            await event.reply(f'❌ Error: {str(e)}')
    
    async def show_groups_list(self, event):
        try:
            groups = db.get_target_groups()
            if not groups:
                await event.reply('📭 Tidak ada grup target')
                return
            
            response = "👥 **GRUP TARGET:**\n\n"
            for group in groups:
                group_id, group_name, is_active, added_at = group[1], group[2], group[3], group[4]
                response += f"💬 **{group_name}**\n"
                response += f"🆔 `{group_id}`\n"
                response += f"📅 {added_at}\n\n"
            
            await event.reply(response, buttons=self.get_groups_menu())
            
        except Exception as e:
            await event.reply(f'❌ Error: {str(e)}')
    
    async def show_group_settings(self, event):
        groups = db.get_target_groups()
        total_groups = len(groups)
        
        settings_text = f'''
🔧 **GROUP SETTINGS**

👥 Total Groups: {total_groups}
⚡ Active Groups: {total_groups}
📊 Max Groups: Unlimited

**Commands:**
• Kirim /add_group di grup untuk menambah
• Gunakan menu Remove Group untuk hapus
• Broadcast otomatis ke semua grup aktif
        '''
        await event.reply(settings_text)
    
    async def show_settings(self, event):
        delay = db.get_setting('broadcast_delay', '2')
        interval = db.get_setting('broadcast_interval', '600')
        auto_start = db.get_setting('auto_start', '0')
        max_groups = db.get_setting('max_groups_per_hour', '50')
        
        settings_text = f'''
⚙️ **BOT SETTINGS**

⏰ Broadcast Delay: {delay} detik
🔄 Broadcast Interval: {interval} detik
🚀 Auto Start: {'✅ ON' if auto_start == '1' else '❌ OFF'}
📊 Max Groups/Hour: {max_groups}
🌐 Language: Indonesian

**Gunakan menu di bawah untuk mengubah settings**
        '''
        await event.reply(settings_text, buttons=self.get_settings_menu())
    
    async def show_statistics(self, event):
        messages_count = len(db.get_messages())
        groups_count = len(db.get_target_groups())
        total_broadcasts = messages_count * groups_count
        
        stats_text = f'''
📈 **STATISTICS**

📝 Total Messages: {messages_count}
👥 Total Groups: {groups_count}
📊 Estimated Broadcasts: {total_broadcasts}
🔄 Status: {'🟢 Active' if self.is_running else '🔴 Inactive'}
⏲️ Uptime: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

💡 **Tips:** 
- Gunakan delay 2-5 detik untuk hasil optimal
- Monitor grup secara berkala
- Backup pesan penting
        '''
        await event.reply(stats_text)
    
    async def start_broadcast_handler(self, event):
        if not self.is_running:
            self.is_running = True
            asyncio.create_task(self.broadcast_loop())
            await event.reply('🚀 **BROADCAST DIMULAI!**\nAuto sender aktif 24/7', buttons=self.get_main_menu())
            logger.info("Broadcast started")
        else:
            await event.reply('⚠️ Broadcast sudah berjalan', buttons=self.get_main_menu())
    
    async def stop_broadcast_handler(self, event):
        self.is_running = False
        await event.reply('🛑 **BROADCAST DIHENTIKAN!**', buttons=self.get_main_menu())
        logger.info("Broadcast stopped")
    
    async def broadcast_message(self, message_content, delay_seconds=2):
        try:
            groups = db.get_target_groups()
            success_count = 0
            fail_count = 0
            
            for group in groups:
                if not self.is_running:
                    break
                    
                try:
                    group_id = group[1]
                    await self.client.send_message(group_id, message_content)
                    success_count += 1
                    logger.info(f"✅ Sent to group {group_id}")
                    
                    # Apply delay
                    await asyncio.sleep(delay_seconds)
                    
                except Exception as e:
                    fail_count += 1
                    logger.error(f"❌ Failed to send to group {group_id}: {str(e)}")
                    continue
            
            return success_count, fail_count
            
        except Exception as e:
            logger.error(f"❌ Broadcast error: {str(e)}")
            return 0, 0
    
    async def broadcast_loop(self):
        """Main 24/7 broadcast loop"""
        logger.info("🔄 Starting 24/7 broadcast loop...")
        
        while self.is_running:
            try:
                messages = db.get_messages()
                groups = db.get_target_groups()
                delay = int(db.get_setting('broadcast_delay', '2'))
                interval = int(db.get_setting('broadcast_interval', '600'))
                
                if not messages:
                    logger.info("⏳ No messages to broadcast")
                elif not groups:
                    logger.info("⏳ No target groups")
                else:
                    total_success = 0
                    total_fail = 0
                    
                    for message in messages:
                        if not self.is_running:
                            break
                            
                        msg_id, content, media_type, media_url, is_active, msg_delay, created_at = message
                        actual_delay = msg_delay or delay
                        
                        if is_active:
                            success, fail = await self.broadcast_message(content, actual_delay)
                            total_success += success
                            total_fail += fail
                            logger.info(f"📤 Broadcast ID {msg_id}: {success}✅ {fail}❌ (Delay: {actual_delay}s)")
                
                # Wait for next broadcast cycle
                logger.info(f"⏳ Waiting {interval} seconds for next broadcast...")
                for i in range(interval):
                    if not self.is_running:
                        break
                    await asyncio.sleep(1)
                    
            except Exception as e:
                logger.error(f"❌ Broadcast loop error: {e}")
                await asyncio.sleep(60)

async def main():
    bot = TelegramAutoSender()
    
    try:
        await bot.initialize()
        logger.info("🤖 Advanced Bot is running on Railway...")
        await bot.client.run_until_disconnected()
        
    except Exception as e:
        logger.error(f"❌ Main error: {e}")
        await asyncio.sleep(30)
        asyncio.create_task(main())

if __name__ == '__main__':
    logger.info("🚀 Starting Advanced Railway Telegram Auto Sender...")
    asyncio.run(main())
