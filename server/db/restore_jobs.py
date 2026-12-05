class RestoreQueueFull(Exception):
    pass


class RestoreSlotQueued(Exception):
    pass


class RestoreJobs:
    async def add_restore_job(self, device, profile, title, slot, save_id, package):
        async with self.transaction():
            total = await self.one(
                "SELECT count(*) AS count FROM restore_jobs WHERE device_id=? AND status='queued'", (device,)
            )
            if total["count"] >= 16:
                raise RestoreQueueFull
            existing = await self.one(
                """SELECT id FROM restore_jobs WHERE device_id=? AND ps4_user_id=? AND title_id=?
                   AND slot=? AND status='queued'""", (device, profile, title, slot)
            )
            if existing:
                raise RestoreSlotQueued
            row = await self.one(
                """INSERT INTO restore_jobs(device_id, ps4_user_id, title_id, slot, save_id, package)
                   VALUES (?, ?, ?, ?, ?, ?) RETURNING id""", (device, profile, title, slot, save_id, package)
            )
            return row["id"]

    async def pending_restore_job(self, device, title, profile):
        query = """SELECT restore_jobs.id, title_id, slot, save_id, package, console_profiles.account_id
                   FROM restore_jobs LEFT JOIN console_profiles USING(device_id, ps4_user_id)
                   WHERE restore_jobs.device_id=? AND restore_jobs.ps4_user_id=? AND status='queued'"""
        params = (device, profile)
        if title is not None:
            query += " AND title_id=?"
            params += (title,)
        async with self.lock:
            return await self.one(query + " ORDER BY restore_jobs.id LIMIT 1", params)

    async def get_restore_job(self, device, job):
        async with self.lock:
            return await self.one(
                "SELECT * FROM restore_jobs WHERE id=? AND device_id=? AND status='queued'", (job, device)
            )

    async def acknowledge_restore_job(self, device, job, success):
        async with self.transaction():
            return await self.one(
                """UPDATE restore_jobs SET status=? WHERE id=? AND device_id=? AND status='queued'
                   RETURNING package, slot""", ("done" if success else "failed", job, device)
            )
