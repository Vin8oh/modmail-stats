
import discord
from discord.ext import commands
from datetime import datetime, timezone

from core import checks
from core.models import PermissionLevel


class Stats(commands.Cog):
    """Persistent ModMail staff and ticket statistics."""

    def __init__(self, bot):
        self.bot = bot
        self.coll = bot.api.get_plugin_partition(self)

    def ticket_id(self, thread):
        channel = getattr(thread, "channel", None)
        return str(channel.id if channel else thread.id)

    @staticmethod
    def format_duration(seconds):
        seconds = int(seconds)
        days, seconds = divmod(seconds, 86400)
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)

        parts = []
        if days:
            parts.append(f"{days}d")
        if hours:
            parts.append(f"{hours}h")
        if minutes:
            parts.append(f"{minutes}m")
        if seconds or not parts:
            parts.append(f"{seconds}s")

        return " ".join(parts)

    @commands.Cog.listener()
    async def on_thread_ready(self, thread, creator, category, initial_message):
        ticket_id = self.ticket_id(thread)

        await self.coll.update_one(
            {"_id": f"ticket:{ticket_id}"},
            {
                "$setOnInsert": {
                    "ticket_id": ticket_id,
                    "opened_at": datetime.now(timezone.utc),
                    "staff_ids": [],
                    "closed": False,
                }
            },
            upsert=True,
        )

    @commands.Cog.listener()
    async def on_thread_reply(self, thread, from_mod, message, anonymous, plain):
        if not from_mod or message.author.bot:
            return

        ticket_id = self.ticket_id(thread)
        staff_id = str(message.author.id)

        result = await self.coll.update_one(
            {"_id": f"ticket:{ticket_id}"},
            {
                "$addToSet": {"staff_ids": staff_id},
                "$setOnInsert": {
                    "ticket_id": ticket_id,
                    "opened_at": datetime.now(timezone.utc),
                    "closed": False,
                },
            },
            upsert=True,
        )

        # Give this staff member credit only once per ticket.
        if result.modified_count or result.upserted_id:
            await self.coll.update_one(
                {"_id": f"staff:{staff_id}"},
                {
                    "$inc": {"handled_tickets": 1},
                    "$setOnInsert": {"user_id": staff_id},
                },
                upsert=True,
            )

    @commands.Cog.listener()
    async def on_thread_close(
        self, thread, closer, silent, delete_channel, message, scheduled
    ):
        ticket_id = self.ticket_id(thread)
        ticket_key = f"ticket:{ticket_id}"

        ticket = await self.coll.find_one({"_id": ticket_key})

        # Prevent counting the same ticket closure more than once.
        if ticket and ticket.get("closed"):
            return

        now = datetime.now(timezone.utc)
        opened_at = ticket.get("opened_at") if ticket else now

        if opened_at.tzinfo is None:
            opened_at = opened_at.replace(tzinfo=timezone.utc)

        duration = max(0, (now - opened_at).total_seconds())

        await self.coll.update_one(
            {"_id": ticket_key},
            {
                "$set": {
                    "closed": True,
                    "closed_at": now,
                    "resolution_seconds": duration,
                },
                "$setOnInsert": {
                    "ticket_id": ticket_id,
                    "opened_at": now,
                    "staff_ids": [],
                },
            },
            upsert=True,
        )

        await self.coll.update_one(
            {"_id": "global"},
            {
                "$inc": {
                    "closed_tickets": 1,
                    "total_resolution_seconds": duration,
                }
            },
            upsert=True,
        )

        if closer and not closer.bot:
            staff_id = str(closer.id)

            await self.coll.update_one(
                {"_id": f"staff:{staff_id}"},
                {
                    "$inc": {"closed_tickets": 1},
                    "$setOnInsert": {"user_id": staff_id},
                },
                upsert=True,
            )

    @commands.command(name="stats")
    @checks.has_permissions(PermissionLevel.MODERATOR)
    async def stats(self, ctx, member: discord.Member = None):
        if member:
            staff_id = str(member.id)
            data = await self.coll.find_one({"_id": f"staff:{staff_id}"}) or {}

            embed = discord.Embed(
                title=f"Staff Statistics — {member.display_name}",
                color=discord.Color.blurple(),
            )
            embed.add_field(
                name="Tickets Handled",
                value=str(data.get("handled_tickets", 0)),
                inline=True,
            )
            embed.add_field(
                name="Tickets Closed",
                value=str(data.get("closed_tickets", 0)),
                inline=True,
            )
            await ctx.send(embed=embed)
            return

        data = await self.coll.find_one({"_id": "global"}) or {}

        closed = data.get("closed_tickets", 0)
        total_time = data.get("total_resolution_seconds", 0)
        average = total_time / closed if closed else 0

        total_handled = 0
        cursor = self.coll.find({"_id": {"$regex": "^staff:"}})

        async for staff_data in cursor:
            total_handled += staff_data.get("handled_tickets", 0)

        embed = discord.Embed(
            title="ModMail Statistics",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Tickets Closed",
            value=str(closed),
            inline=True,
        )
        embed.add_field(
            name="Staff Ticket Credits",
            value=str(total_handled),
            inline=True,
        )
        embed.add_field(
            name="Average Resolution Time",
            value=self.format_duration(average),
            inline=False,
        )

        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Stats(bot))
