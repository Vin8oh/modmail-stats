
import discord
from discord.ext import commands
from datetime import datetime, timezone

from core import checks
from core.models import PermissionLevel


class Stats(commands.Cog):
    """Stats - Persistent ModMail staff statistics."""

    def __init__(self, bot):
        self.bot = bot
        self.coll = bot.api.get_plugin_partition(self)

    def ticket_id(self, thread):
        return str(thread.channel.id)

    def staff_id(self, user):
        return str(user.id)

    async def get_staff_stats(self, user_id):
        return await self.coll.find_one({
            "_id": f"staff:{user_id}"
        }) or {}

    # ---------------------------------
    # TRACK STAFF REPLIES
    # ---------------------------------

    @commands.Cog.listener()
    async def on_thread_reply(
        self, thread, from_mod, message, anonymous, plain
    ):
        if not from_mod:
            return

        staff_id = self.staff_id(message.author)
        ticket_id = self.ticket_id(thread)

        # Add staff member to ticket only once
        result = await self.coll.update_one(
            {"_id": f"ticket:{ticket_id}"},
            {
                "$addToSet": {"staff_ids": staff_id},
                "$setOnInsert": {
                    "ticket_id": ticket_id,
                    "closed": False,
                },
            },
            upsert=True,
        )

        # Only award credit for a new staff member
        if result.modified_count or result.upserted_id:
            await self.coll.update_one(
                {"_id": f"staff:{staff_id}"},
                {
                    "$inc": {"handled_tickets": 1},
                    "$setOnInsert": {"user_id": staff_id},
                },
                upsert=True,
            )

    # ---------------------------------
    # TRACK CLOSED TICKETS
    # ---------------------------------

    @commands.Cog.listener()
    async def on_thread_close(
        self, thread, closer, silent,
        delete_channel, message, scheduled
    ):
        ticket_id = self.ticket_id(thread)

        ticket = await self.coll.find_one({
            "_id": f"ticket:{ticket_id}"
        })

        if ticket and ticket.get("closed"):
            return

        now = datetime.now(timezone.utc)

        created_at = thread.channel.created_at
        duration = max(
            0,
            (now - created_at).total_seconds()
        )

        await self.coll.update_one(
            {"_id": f"ticket:{ticket_id}"},
            {
                "$set": {
                    "closed": True,
                    "closed_at": now,
                    "resolution_seconds": duration,
                },
                "$setOnInsert": {
                    "ticket_id": ticket_id,
                    "staff_ids": [],
                },
            },
            upsert=True,
        )

        # Update global statistics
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

        # Credit the staff member who closed the ticket
        if closer and hasattr(closer, "id"):
            staff_id = self.staff_id(closer)

            await self.coll.update_one(
                {"_id": f"staff:{staff_id}"},
                {
                    "$inc": {"closed_tickets": 1},
                    "$setOnInsert": {"user_id": staff_id},
                },
                upsert=True,
            )

    # ---------------------------------
    # STATS COMMAND
    # ---------------------------------

    @commands.command(name="stats")
    @checks.has_permissions(PermissionLevel.MODERATOR)
    async def stats(self, ctx, *, target: str = None):
        """Display ModMail statistics."""

        # Global statistics
        if target is None:
            global_stats = await self.coll.find_one({
                "_id": "global"
            }) or {}

            closed = global_stats.get("closed_tickets", 0)
            total_time = global_stats.get(
                "total_resolution_seconds", 0
            )

            average = total_time / closed if closed else 0

            embed = discord.Embed(
                title="ModMail Statistics",
                color=discord.Color.blurple(),
            )

            embed.add_field(
                name="Tickets Closed",
                value=f"**{closed:,}**",
                inline=True,
            )

            embed.add_field(
                name="Average Resolution Time",
                value=self.format_duration(average),
                inline=True,
            )

            cursor = self.coll.find({
                "_id": {"$regex": "^staff:"}
            })

            staff_total = 0
            async for entry in cursor:
                staff_total += entry.get("handled_tickets", 0)

            embed.add_field(
                name="Staff Handled Tickets",
                value=f"**{staff_total:,}**",
                inline=False,
            )

            return await ctx.send(embed=embed)

        # Personal statistics
        if target.lower() == "me":
            member = ctx.author
        elif ctx.message.mentions:
            member = ctx.message.mentions[0]
        else:
            return await ctx.send(
                "Please mention a staff member or use `.stats me`."
            )

        data = await self.get_staff_stats(str(member.id))

        embed = discord.Embed(
            title=f"{member.display_name}'s Statistics",
            color=discord.Color.blurple(),
        )

        embed.set_thumbnail(url=member.display_avatar.url)

        embed.add_field(
            name="Tickets Handled",
            value=f"**{data.get('handled_tickets', 0):,}**",
            inline=True,
        )

        embed.add_field(
            name="Tickets Closed",
            value=f"**{data.get('closed_tickets', 0):,}**",
            inline=True,
        )

        await ctx.send(embed=embed)

    # ---------------------------------
    # DURATION FORMATTER
    # ---------------------------------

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

        if not parts:
            parts.append(f"{seconds}s")

        return " ".join(parts[:2])


async def setup(bot):
    await bot.add_cog(Stats(bot))
